"""Explicit LangGraph workflow for the Talent Market Scout."""

from __future__ import annotations

import json
import re
import uuid
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

try:
    from langgraph.checkpoint.memory import MemorySaver
except ImportError:  # LangGraph's newer name for the in-memory saver
    from langgraph.checkpoint.memory import InMemorySaver as MemorySaver

from app.analysis import build_analysis, deterministic_metrics
from app.config import MAX_ADZUNA_CALLS_PER_RUN, make_model, minimum_postings, target_postings
from app.jobs import search_jobs
from app.schemas import HiringRequest, Insight, IntakeResult, MarketAnalysis, MarketBrief, Recommendations, ScoutState, SearchPlan


def _dict(model: Any) -> dict[str, Any]:
    return model.model_dump(mode="json")


def _get_request(state: ScoutState) -> HiringRequest:
    return HiringRequest.model_validate(state.get("request") or {})


def _dedupe(existing: list[dict], fresh: list[dict]) -> list[dict]:
    seen: set[str] = set()
    combined: list[dict] = []
    for index, posting in enumerate([*existing, *fresh]):
        identifier = posting.get("id") or posting.get("url")
        if not identifier:
            identifier = "|".join(str(posting.get(key, "")).casefold().strip() for key in ("title", "company", "location"))
        key = str(identifier or f"row-{index}").casefold()
        if key in seen:
            continue
        seen.add(key)
        combined.append(posting)
    return combined


_NON_DISTINCT_TITLE_WORDS = {
    "senior", "sr", "junior", "jr", "staff", "principal", "associate", "remote",
    "hybrid", "onsite", "on-site", "fulltime", "full-time", "parttime", "part-time",
}


def _title_tokens(value: str) -> list[str]:
    words = re.findall(r"[a-z0-9+#]+", value.casefold())
    tokens = []
    for word in words:
        if word in _NON_DISTINCT_TITLE_WORDS:
            continue
        if word.endswith("ies") and len(word) > 5:
            word = word[:-3] + "y"
        elif word.endswith("s") and not word.endswith(("ss", "us", "is")) and len(word) > 4:
            word = word[:-1]
        tokens.append(word)
    return tokens


def _title_is_relevant(title: str, title_queries: list[str]) -> bool:
    """Require a meaningful title match after the broad what_or retrieval."""
    title_tokens = _title_tokens(title)
    if not title_tokens:
        return False
    title_text = " ".join(title_tokens)
    for query in title_queries:
        query_tokens = _title_tokens(query)
        if not query_tokens:
            continue
        if len(query_tokens) == 1 and query_tokens[0] in title_tokens:
            return True
        query_text = " ".join(query_tokens)
        if query_text in title_text:
            return True
        overlap = len(set(query_tokens) & set(title_tokens))
        if len(query_tokens) >= 2 and overlap >= 2 and overlap / len(set(query_tokens)) >= 0.67:
            return True
    return False


def _safe_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, default=str)


def _intake_node(state: ScoutState) -> dict:
    model = make_model().with_structured_output(IntakeResult)
    original = state.get("original_request", "").strip()
    prompt = [
        SystemMessage(content=(
            "You intake a hiring market research request. Extract the role and geographic location. "
            "Treat a generic role like 'engineer' or a broad ambiguous region like 'Texas' as unclear when "
            "the job family or useful market scope cannot be inferred. Ask 1-3 targeted questions only when "
            "answers materially change the search. If it is clear enough to search, set is_clear=true and questions=[]. "
            "Never invent details the user did not provide; optional fields may be null."
        )),
        HumanMessage(content=f"Hiring request: {original}"),
    ]
    result = model.invoke(prompt)
    questions = result.questions[:3] if not result.is_clear else []
    return {
        "request": _dict(result.request),
        "is_clear": result.is_clear,
        "questions": questions,
        "intake_reason": result.reason,
        "clarification_answers": "",
    }


def _clarify_node(state: ScoutState) -> dict:
    # The node resumes here with the supplied value after the UI invokes Command(resume=...).
    answers = interrupt({
        "kind": "clarification",
        "questions": state.get("questions", [])[:3],
        "request": state.get("request", {}),
        "why": state.get("intake_reason", "More detail will improve the search."),
    })
    answer_text = answers if isinstance(answers, str) else _safe_json(answers)
    original = state.get("original_request", "")
    result = make_model().with_structured_output(IntakeResult).invoke([
        SystemMessage(content=(
            "Refine the parsed hiring request with the user's clarification. Use only supplied facts. "
            "If still uncertain, make the narrowest reasonable interpretation and state the uncertainty in reason. "
            "Return is_clear=true; the graph allows one clarification pause."
        )),
        HumanMessage(content=f"Original request: {original}\nCurrent parsed request: {_safe_json(state.get('request', {}))}\nUser answers: {answer_text}"),
    ])
    return {
        "request": _dict(result.request),
        "is_clear": result.is_clear,
        "clarification_answers": answer_text,
        "intake_reason": result.reason,
    }


def _plan_node(state: ScoutState) -> dict:
    request = _get_request(state)
    model = make_model().with_structured_output(SearchPlan)
    plan = model.invoke([
        SystemMessage(content=(
            "Create a practical Adzuna job search plan. Choose a two-letter Adzuna country code consistent with the location. "
            "Give 2-5 distinct title query variants, a specific searchable location, and a recent date window. "
            "Do not add seniority or work arrangement unless present in the request."
        )),
        HumanMessage(content=f"Hiring request: {_safe_json(_dict(request))}\nTarget postings: {target_postings()}"),
    ])
    return {
        "search_plan": _dict(plan),
        "search_attempt": 0,
        "api_calls_used": 0,
        "cache_hits": 0,
        "excluded_irrelevant_postings": 0,
        "use_cache": bool(state.get("use_cache", True)),
        "stop_search": False,
        "postings": [],
        "search_notes": [f"Initial plan: {plan.rationale}"],
    }


def _fetch_node(state: ScoutState) -> dict:
    plan = SearchPlan.model_validate(state.get("search_plan", {}))
    model = make_model()
    tool_model = model.bind_tools([search_jobs], tool_choice="any")
    tool_map = {search_jobs.name: search_jobs}
    prompt = [
        SystemMessage(content=(
            "Use the search_jobs tool exactly once. Choose the supplied title variants that are close synonyms for the same "
            "role family; do not add unrelated titles. Adzuna's what_or search matches any supplied word, so use only the "
            "planned variants. Search the planned location and country, first page, and date window. The graph filters titles "
            "for relevance and can broaden the plan up to twice if there are too few unique ads."
        )),
        HumanMessage(content=f"Plan: {_safe_json(_dict(plan))}\nSearch attempt: {state.get('search_attempt', 0)}"),
    ]
    try:
        response = tool_model.invoke(prompt)
        fresh: list[dict] = []
        call_notes: list[str] = []
        calls_used = 0
        cache_hits = 0
        excluded_count = 0
        stop_search = bool(state.get("stop_search", False))
        for call in response.tool_calls[:1]:
            tool = tool_map.get(call.get("name", ""))
            if tool is None:
                continue
            args = dict(call.get("args") or {})
            # Keep the model's selection inside the approved plan and run budget.
            selected_queries = args.get("title_queries", [])
            if not isinstance(selected_queries, list):
                selected_queries = []
            selected_queries = [query for query in selected_queries if query in plan.title_queries]
            if not selected_queries:
                selected_queries = plan.title_queries
            args["title_queries"] = selected_queries[:5]
            args["location"] = plan.location
            args["country_code"] = plan.country_code
            args["page"] = 1
            args["max_days_old"] = plan.date_window_days
            args["use_cache"] = bool(state.get("use_cache", True))
            args["allow_api_call"] = int(state.get("api_calls_used", 0)) < MAX_ADZUNA_CALLS_PER_RUN
            result = tool.invoke(args)
            calls_used += int(result.get("api_calls_used", 0))
            cache_hits += int(bool(result.get("cache_hit", False)))
            candidates = result.get("jobs", [])
            relevant = [job for job in candidates if _title_is_relevant(job.get("title", ""), selected_queries)]
            excluded_count += len(candidates) - len(relevant)
            fresh.extend(relevant)
            if result.get("error"):
                call_notes.append(f"Search attempt {state.get('search_attempt', 0) + 1}: {result['error']}")
            else:
                source = "cache" if result.get("cache_hit") else "Adzuna"
                call_notes.append(
                    f"{source} returned {len(candidates)} ads for the planned title variants; "
                    f"{len(relevant)} passed title relevance filtering."
                )
            stop_search = stop_search or bool(result.get("stop_search", False))
        all_postings = _dedupe(state.get("postings", []), fresh)
        if not call_notes:
            call_notes.append("The model returned no usable Adzuna search calls.")
        return {
            "postings": all_postings,
            "api_calls_used": min(MAX_ADZUNA_CALLS_PER_RUN, int(state.get("api_calls_used", 0)) + calls_used),
            "cache_hits": int(state.get("cache_hits", 0)) + cache_hits,
            "excluded_irrelevant_postings": int(state.get("excluded_irrelevant_postings", 0)) + excluded_count,
            "stop_search": stop_search,
            "search_notes": [*state.get("search_notes", []), *call_notes],
        }
    except Exception as exc:
        # Model/tool construction errors do not expose request credentials or count as Adzuna calls.
        note = f"Search attempt {state.get('search_attempt', 0) + 1} could not be completed ({type(exc).__name__})."
        return {"search_notes": [*state.get("search_notes", []), note], "error": note}


def _route_after_fetch(state: ScoutState) -> str:
    enough = len(state.get("postings", [])) >= minimum_postings()
    exhausted = state.get("search_attempt", 0) >= 2
    budget_exhausted = int(state.get("api_calls_used", 0)) >= MAX_ADZUNA_CALLS_PER_RUN
    return "analyze" if enough or exhausted or budget_exhausted or state.get("stop_search", False) else "broaden"


def _broaden_node(state: ScoutState) -> dict:
    current = SearchPlan.model_validate(state.get("search_plan", {}))
    model = make_model().with_structured_output(SearchPlan)
    broadened = model.invoke([
        SystemMessage(content=(
            "Broaden this job search once because it has too few unique ads. Keep the same country and geographic scope. "
            "Add adjacent but still relevant titles, remove unnecessary qualifiers, and expand the date window up to 90 days. "
            "Do not create unrelated roles."
        )),
        HumanMessage(content=(
            f"Original role: {_safe_json(state.get('request', {}))}\n"
            f"Current plan: {_safe_json(_dict(current))}\n"
            f"Unique postings so far: {len(state.get('postings', []))}"
        )),
    ])
    # Keep geography fixed even if the model proposes an overly broad rewrite.
    broadened = broadened.model_copy(update={
        "location": current.location,
        "country_code": current.country_code,
        "date_window_days": max(current.date_window_days, broadened.date_window_days),
    })
    return {
        "search_plan": _dict(broadened),
        "search_attempt": state.get("search_attempt", 0) + 1,
        "search_notes": [*state.get("search_notes", []), f"Broadened attempt {state.get('search_attempt', 0) + 1}: {broadened.rationale}"],
    }


def _analyze_node(state: ScoutState) -> dict:
    postings = state.get("postings", [])
    notes = list(state.get("search_notes", []))
    try:
        analysis = build_analysis(postings, make_model())
    except Exception as exc:
        # Keep deterministic metrics even if skill extraction is unavailable.
        metrics = deterministic_metrics(postings)
        analysis = {**metrics, "skills": [], "skill_counts": {}, "model_context": {"metrics": metrics}}
        notes.append(f"Skill extraction was unavailable: {exc}")

    request = _get_request(state)
    context = {
        "request": _dict(request),
        "metrics": {k: v for k, v in analysis.items() if k != "model_context"},
        "sample_postings": analysis.get("model_context", {}).get("sample_postings", []),
    }
    try:
        model = make_model().with_structured_output(MarketAnalysis)
        interpretation = model.invoke([
            SystemMessage(content=(
                "Interpret this job-ad snapshot conservatively. Do not claim candidate supply, time-to-fill, or market growth "
                "from job ads alone. Treat listing volume and requested skills as directional signals. Use only the supplied "
                "evidence, explain uncertainty, and choose a hiring outlook label with a one-line reason. If there are no ads, "
                "say the market cannot be assessed from this run and use Low confidence."
            )),
            HumanMessage(content=_safe_json(context)),
        ])
        analysis.update(_dict(interpretation))
    except Exception as exc:
        count = len(postings)
        outlook = "Competitive" if count else "Hard to fill"
        analysis.update({
            "market_narrative": f"The run found {count} unique postings. Model interpretation was unavailable, so treat this as a limited snapshot.",
            "outlook": outlook,
            "outlook_reason": "There is not enough evidence in this run to infer candidate supply or time-to-fill.",
            "outlook_confidence": "Low",
        })
        notes.append(f"Market interpretation fell back to a low-confidence summary: {exc}")
    return {"analysis": analysis, "search_notes": notes}


def _confidence_for_count(count: int) -> str:
    if count >= 50:
        return "High"
    if count >= 15:
        return "Medium"
    return "Low"


def _write_brief_node(state: ScoutState) -> dict:
    request = _get_request(state)
    analysis = state.get("analysis", {})
    count = int(analysis.get("posting_count", 0))
    salary = analysis.get("salary", {})
    skill_counts = analysis.get("skill_counts", {})
    skills = analysis.get("skills", [])[:8]
    insights: list[Insight] = [Insight(
        finding=f"The search returned {count} unique job postings.",
        confidence=_confidence_for_count(count),
        evidence_count=count,
        caveat="Ad counts reflect this API search snapshot, not the full labor market or candidate supply.",
        source_posting_urls=analysis.get("posting_source_urls", []),
    )]

    dated_count = int(analysis.get("dated_posting_count", 0))
    recent = int(analysis.get("postings_last_30_days", 0))
    if dated_count:
        insights.append(Insight(
            finding=f"{recent} of {dated_count} postings with a parseable date were listed in the last 30 days.",
            confidence=_confidence_for_count(dated_count),
            evidence_count=dated_count,
            source_posting_urls=analysis.get("dated_source_urls", []),
        ))

    top_employers = analysis.get("top_employers", [])
    if top_employers:
        names = ", ".join(row["name"] for row in top_employers[:5])
        employer_evidence = sum(row["count"] for row in top_employers[:5])
        insights.append(Insight(
            finding=f"Most frequently observed employers: {names}.",
            confidence=_confidence_for_count(employer_evidence),
            evidence_count=employer_evidence,
            caveat="Employer frequency is based only on the postings returned in this run.",
            source_posting_urls=list(dict.fromkeys(url for row in top_employers[:5] for url in row.get("source_urls", []))),
        ))

    top_titles = analysis.get("top_titles", [])

    if skills:
        first = skills[0]
        skill_count = int(skill_counts.get(first, 0))
        insights.append(Insight(
            finding=f"{first} was the most frequently extracted skill in the analyzed postings.",
            confidence=_confidence_for_count(skill_count),
            evidence_count=skill_count,
            caveat="Skills are extracted from job-ad text and normalized for common spelling variants.",
            source_posting_urls=analysis.get("skill_sources", {}).get(first, []),
        ))

    disclosure_share = float(salary.get("disclosure_share", 0))
    disclosed_count = int(salary.get("disclosed_count", 0))
    if salary.get("median") is not None:
        salary_text = f"{salary.get('currency')} {salary.get('p25')}–{salary.get('p75')} per year (normalized from reported periods)"
        insights.append(Insight(
            finding=f"Comparable disclosed pay has a median of {salary.get('currency')} {salary.get('median')} per year; the middle 50% spans {salary.get('p25')}–{salary.get('p75')}.",
            confidence=_confidence_for_count(int(salary.get("comparable_count", 0))),
            evidence_count=int(salary.get("comparable_count", 0)),
            source_posting_urls=salary.get("comparable_source_urls", []),
        ))
    else:
        salary_text = "Not enough comparable pay data to recommend a salary band"
        insights.append(Insight(
            finding=f"{disclosed_count} of {count} postings disclosed pay ({disclosure_share:.0%}); {salary.get('predicted_count', 0)} additional postings had predicted pay estimates that were excluded.",
            confidence="Low",
            evidence_count=disclosed_count,
            caveat="No salary period is inferred when the source does not report one.",
            source_posting_urls=analysis.get("salary_disclosure_source_urls", []),
        ))

    summary = str(analysis.get("market_narrative") or f"The search found {count} postings for {request.role} in {request.location}.")
    sentences = [s for s in re.split(r"(?<=[.!?])\s+", summary.strip()) if s]
    if len(sentences) > 3:
        summary = " ".join(sentences[:3])
    if len(sentences) < 2:
        summary += f" The snapshot includes {count} postings and should be treated as directional evidence, not a measure of candidate supply."

    run_notes = [
        f"Original request: {state.get('original_request', '')}",
        f"Clarification questions: {_safe_json(state.get('questions', []))}",
        f"Clarification answers: {state.get('clarification_answers') or 'None'}",
        f"Postings analyzed: {count}",
        f"Search attempts (including initial): {state.get('search_attempt', 0) + 1}",
        f"Adzuna requests used: {state.get('api_calls_used', 0)}/{MAX_ADZUNA_CALLS_PER_RUN}; cache hits: {state.get('cache_hits', 0)}",
        f"Ads excluded by title relevance check: {state.get('excluded_irrelevant_postings', 0)}",
        *state.get("search_notes", []),
    ]
    brief = MarketBrief(
        role=request.role,
        location=request.location,
        summary=summary,
        insights=insights,
        recommendations=Recommendations(
            suggested_job_title=top_titles[0]["name"] if top_titles else request.role,
            salary_band=salary_text,
            top_skills_to_feature=skills,
        ),
        hiring_outlook=analysis.get("outlook", "Hard to fill"),
        outlook_reason=analysis.get("outlook_reason", "Insufficient evidence to infer candidate supply or time-to-fill."),
        run_notes=run_notes,
    )
    brief_json = _dict(brief)
    return {"brief": brief_json, "brief_markdown": render_markdown(brief)}


def render_markdown(brief: MarketBrief) -> str:
    lines = [
        f"# Talent Market Brief: {brief.role} in {brief.location}",
        "",
        "## Summary",
        brief.summary,
        "",
        "## Insights",
    ]
    for insight in brief.insights:
        caveat = f" Caveat: {insight.caveat}" if insight.caveat else ""
        shown_sources = insight.source_posting_urls[:5]
        source_text = " Sources: " + ", ".join(f"[ad {i + 1}]({url})" for i, url in enumerate(shown_sources)) if shown_sources else " Sources: none available."
        if len(insight.source_posting_urls) > len(shown_sources):
            source_text += f" (+{len(insight.source_posting_urls) - len(shown_sources)} in JSON)"
        lines.append(f"- **{insight.finding}** Confidence: {insight.confidence}; evidence: n={insight.evidence_count}.{caveat}{source_text}")
    lines.extend([
        "",
        "## Recommendations",
        f"- Suggested title: {brief.recommendations.suggested_job_title or 'Not available'}",
        f"- Salary band: {brief.recommendations.salary_band or 'Not available'}",
        f"- Skills to feature: {', '.join(brief.recommendations.top_skills_to_feature) or 'No skills extracted'}",
        "",
        "## Hiring outlook",
        f"**{brief.hiring_outlook}.** {brief.outlook_reason}",
        "",
        "## Run notes",
    ])
    lines.extend(f"- {note}" for note in brief.run_notes)
    return "\n".join(lines)


def build_graph():
    """Compile the graph with an in-memory checkpointer for pause/resume."""
    builder = StateGraph(ScoutState)
    builder.add_node("intake", _intake_node)
    builder.add_node("clarify", _clarify_node)
    builder.add_node("plan_search", _plan_node)
    builder.add_node("fetch_postings", _fetch_node)
    builder.add_node("broaden_search", _broaden_node)
    builder.add_node("analyze_market", _analyze_node)
    builder.add_node("write_brief", _write_brief_node)

    builder.add_edge(START, "intake")
    builder.add_conditional_edges(
        "intake",
        lambda state: "clarify" if not state.get("is_clear", False) else "plan_search",
        {"clarify": "clarify", "plan_search": "plan_search"},
    )
    builder.add_edge("clarify", "plan_search")
    builder.add_edge("plan_search", "fetch_postings")
    builder.add_conditional_edges(
        "fetch_postings",
        _route_after_fetch,
        {"broaden": "broaden_search", "analyze": "analyze_market"},
    )
    builder.add_edge("broaden_search", "fetch_postings")
    builder.add_edge("analyze_market", "write_brief")
    builder.add_edge("write_brief", END)
    return builder.compile(checkpointer=MemorySaver())


def new_thread_id() -> str:
    return str(uuid.uuid4())


