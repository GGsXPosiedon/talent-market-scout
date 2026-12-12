"""Deterministic market calculations plus structured skill extraction."""

from __future__ import annotations

import re
from collections import Counter
from datetime import datetime, timezone
from statistics import median
from typing import Any

from app.config import analysis_batch_size
from app.schemas import SkillsBatch


SKILL_ALIASES = {
    "postgres": "PostgreSQL",
    "postgresql": "PostgreSQL",
    "js": "JavaScript",
    "javascript": "JavaScript",
    "ts": "TypeScript",
    "typescript": "TypeScript",
    "react.js": "React",
    "reactjs": "React",
    "node.js": "Node.js",
    "nodejs": "Node.js",
    "amazon web services": "AWS",
    "aws": "AWS",
    "google cloud platform": "Google Cloud",
    "gcp": "Google Cloud",
    "microsoft azure": "Azure",
    "ms azure": "Azure",
    "k8s": "Kubernetes",
    "ml": "Machine Learning",
    "machine-learning": "Machine Learning",
    "powerbi": "Power BI",
    "power bi": "Power BI",
}


def canonical_skill(value: str) -> str:
    cleaned = re.sub(r"\s+", " ", value.strip())
    return SKILL_ALIASES.get(cleaned.casefold(), cleaned)


def _percentile(values: list[float], fraction: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = (len(ordered) - 1) * fraction
    lower = int(index)
    upper = min(lower + 1, len(ordered) - 1)
    return round(ordered[lower] + (ordered[upper] - ordered[lower]) * (index - lower), 2)


def _annual_amount(value: float, period: str) -> float | None:
    factors = {"year": 1, "annual": 1, "hour": 2080, "hourly": 2080, "month": 12, "monthly": 12, "week": 52, "weekly": 52, "day": 260, "daily": 260}
    factor = factors.get(period.casefold())
    return value * factor if factor else None


def _salary_stats(postings: list[dict[str, Any]]) -> dict[str, Any]:
    pay_records = []
    disclosed_postings = [
        p for p in postings
        if (p.get("salary_min") is not None or p.get("salary_max") is not None) and not p.get("salary_is_predicted", False)
    ]
    predicted_count = sum(
        (p.get("salary_min") is not None or p.get("salary_max") is not None) and p.get("salary_is_predicted", False)
        for p in postings
    )
    for posting in postings:
        low, high = posting.get("salary_min"), posting.get("salary_max")
        currency, period = posting.get("salary_currency"), posting.get("salary_period")
        if (low is None and high is None) or posting.get("salary_is_predicted", False):
            continue
        if not currency or not period:
            continue
        low_v = _annual_amount(float(low), str(period)) if low is not None else None
        high_v = _annual_amount(float(high), str(period)) if high is not None else None
        if low_v is not None or high_v is not None:
            pay_records.append({"currency": currency, "low": low_v, "high": high_v, "source": _source(posting)})

    if not pay_records:
        return {"disclosed_count": len(disclosed_postings),
                "predicted_count": predicted_count,
                "disclosure_share": (len(disclosed_postings) / len(postings)) if postings else 0,
                "currency": None, "period": None, "min": None, "median": None, "p25": None, "p75": None, "max": None,
                "comparable_count": 0, "comparable_source_urls": []}

    currency = Counter(row["currency"] for row in pay_records).most_common(1)[0][0]
    comparable = [row for row in pay_records if row["currency"] == currency]
    lower_bounds = [row["low"] for row in comparable if row["low"] is not None]
    upper_bounds = [row["high"] for row in comparable if row["high"] is not None]
    posting_estimates = [
        ((row["low"] + row["high"]) / 2) if row["low"] is not None and row["high"] is not None
        else row["low"] if row["low"] is not None else row["high"]
        for row in comparable
    ]
    return {
        "disclosed_count": len(disclosed_postings),
        "predicted_count": predicted_count,
        "disclosure_share": (len(disclosed_postings) / len(postings)) if postings else 0,
        "currency": currency,
        "period": "year (normalized)",
        "min": round(min(lower_bounds), 2) if lower_bounds else None,
        "median": round(median(posting_estimates), 2) if posting_estimates else None,
        "p25": _percentile(posting_estimates, 0.25),
        "p75": _percentile(posting_estimates, 0.75),
        "max": round(max(upper_bounds), 2) if upper_bounds else None,
        "comparable_count": len(comparable),
        "comparable_source_urls": [row["source"] for row in comparable if row["source"]],
    }


def _parse_created(value: str) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _posting_id(posting: dict[str, Any], index: int) -> str:
    return str(posting.get("id") or posting.get("url") or f"posting-{index}")


def _source(posting: dict[str, Any]) -> str:
    return str(posting.get("url") or posting.get("id") or "")


def extract_skills(postings: list[dict[str, Any]], model: Any) -> tuple[list[str], dict[str, int], dict[str, list[str]]]:
    """Extract skills per posting, then canonicalize and count each once per ad."""
    batch_size = analysis_batch_size()
    extractor = model.with_structured_output(SkillsBatch)
    counts: Counter[str] = Counter()
    sources: dict[str, list[str]] = {}
    for start in range(0, len(postings), batch_size):
        batch = postings[start:start + batch_size]
        prepared = [{"posting_id": _posting_id(posting, start + offset),
                     "title": posting.get("title", ""),
                     "description": (posting.get("description") or "")[:5000]}
                    for offset, posting in enumerate(batch)]
        source_by_id = {entry["posting_id"]: _source(batch[index]) for index, entry in enumerate(prepared)}
        result = extractor.invoke([
            ("system", "Extract explicit job skills, tools, methods, and domain competencies from each posting. Ignore generic benefits and employer claims. Return each supplied posting_id exactly once. Count a skill once per posting even if it repeats in the description. Do not infer a skill that is not stated."),
            ("human", str(prepared)),
        ])
        id_to_posting = {entry.posting_id: entry for entry in result.postings}
        for expected in prepared:
            extracted = id_to_posting.get(expected["posting_id"])
            if not extracted:
                continue
            unique_for_ad = {canonical_skill(skill) for skill in extracted.skills if skill.strip()}
            counts.update(unique_for_ad)
            for skill in unique_for_ad:
                source = source_by_id.get(expected["posting_id"], "")
                if source:
                    sources.setdefault(skill, []).append(source)
    return [name for name, _ in counts.most_common(12)], dict(counts), sources


def deterministic_metrics(postings: list[dict[str, Any]]) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    employers = Counter((p.get("company") or "Unknown employer").strip() for p in postings)
    titles = Counter((p.get("title") or "Untitled role").strip() for p in postings)
    salaries = _salary_stats(postings)
    parsed_dates = [(p, _parse_created(p.get("created", ""))) for p in postings]
    dated = [(p, created) for p, created in parsed_dates if created is not None]
    recent = [(p, created) for p, created in dated if 0 <= (now - created).days <= 30]
    return {
        "posting_count": len(postings),
        "dated_posting_count": len(dated),
        "postings_last_30_days": len(recent),
        "posting_source_urls": [src for p in postings if (src := _source(p))],
        "recent_source_urls": [src for p, _ in recent if (src := _source(p))],
        "dated_source_urls": [src for p, _ in dated if (src := _source(p))],
        "top_employers": [
            {"name": name, "count": count, "source_urls": [_source(p) for p in postings if (p.get("company") or "Unknown employer").strip() == name and _source(p)]}
            for name, count in employers.most_common(10)
        ],
        "top_titles": [{"name": name, "count": count} for name, count in titles.most_common(10)],
        "salary": salaries,
        "salary_disclosure_source_urls": [_source(p) for p in postings if (p.get("salary_min") is not None or p.get("salary_max") is not None) and not p.get("salary_is_predicted", False) and _source(p)],
    }


def build_analysis(postings: list[dict[str, Any]], model: Any) -> dict[str, Any]:
    metrics = deterministic_metrics(postings)
    skills, skill_counts, skill_sources = extract_skills(postings, model) if postings else ([], {}, {})
    context = {
        "metrics": metrics,
        "skills_with_posting_counts": [{"skill": name, "count": count} for name, count in sorted(skill_counts.items(), key=lambda item: item[1], reverse=True)[:20]],
        "sample_postings": [{"title": p.get("title"), "company": p.get("company"), "description": (p.get("description") or "")[:700]} for p in postings[:30]],
    }
    return {**metrics, "skills": skills, "skill_counts": skill_counts, "skill_sources": skill_sources, "model_context": context}

