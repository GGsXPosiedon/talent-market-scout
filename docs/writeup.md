# Talent Market Scout

## Architecture

The agent uses a typed LangGraph `StateGraph` to turn a hiring request into a traceable snapshot of public job ads. Separate nodes handle intake, clarification, search planning, Adzuna retrieval, bounded broadening, analysis, and brief generation. Conditional edges make the two routing decisions explicit: whether to pause for clarification, and whether the current sample is large enough to analyze. Gemini is used for language tasks and per-posting skill extraction; Python computes counts, dates, salary comparisons, and source evidence deterministically. Pydantic validates the request, intermediate model outputs, and final JSON brief.

## Human in the loop

For an ambiguous request, intake asks up to three targeted questions. LangGraph `interrupt()` pauses the graph. The React app sends the answer to FastAPI, which resumes that same thread with `Command(resume=...)` and the same thread ID. Clear requests skip the pause. The in-memory checkpointer supports this flow while the API process stays alive.

## Accuracy and limits

The agent retrieves up to 50 relevance-ranked ads per Adzuna request, combines close title variants with `what_or`, checks titles before counting results, and deduplicates across at most two broadenings. A per-run request cap and persistent local budget protect the limited Adzuna test quota; successful searches are cached locally. The brief keeps posting URLs beside evidence. Skill extraction is batched and counts each skill once per posting. Salary percentiles are reported only for disclosed, non-predicted pay with a known currency and period; unknown pay periods are not guessed. These safeguards improve traceability but do not make one search page representative of an entire labor market.

## Failure modes and next steps

Adzuna coverage and ranking vary by location, listings can be stale or duplicated, and job-ad text can omit salary periods or skills. Gemini can misclassify a skill or produce a weak interpretation; structured validation and deterministic fallback metrics reduce failure impact, but high-stakes decisions still need human review. The brief does not infer candidate supply or time-to-fill from listing counts. Next, I would record the walkthrough, publish the reviewed repository, and evaluate title relevance across more job families using cached or independently reviewed examples. A durable checkpointer and a larger labeled evaluation set would be useful follow-up work.
