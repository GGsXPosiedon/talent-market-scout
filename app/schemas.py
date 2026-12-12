"""Typed graph state and validated LLM output models."""

from typing import Literal, TypedDict

from pydantic import BaseModel, Field


class HiringRequest(BaseModel):
    role: str = Field(description="Specific job role or job family")
    location: str = Field(description="City, state, region, or country")
    seniority: str | None = None
    work_arrangement: str | None = Field(default=None, description="Remote, hybrid, on-site, or unknown")
    currency: str | None = Field(default=None, description="Requested reporting currency, if specified")


class IntakeResult(BaseModel):
    request: HiringRequest
    is_clear: bool
    questions: list[str] = Field(default_factory=list, max_length=3)
    reason: str


class SearchPlan(BaseModel):
    title_queries: list[str] = Field(min_length=1, max_length=5)
    location: str
    country_code: str = Field(description="Two-letter Adzuna country code, such as us, gb, or in")
    date_window_days: int = Field(default=30, ge=1, le=90)
    rationale: str


class PostingSkills(BaseModel):
    posting_id: str
    skills: list[str] = Field(default_factory=list, max_length=30)


class SkillsBatch(BaseModel):
    postings: list[PostingSkills]


class Insight(BaseModel):
    finding: str
    confidence: Literal["High", "Medium", "Low"]
    evidence_count: int = Field(ge=0)
    caveat: str | None = None
    source_posting_urls: list[str] = Field(default_factory=list)


class Recommendations(BaseModel):
    suggested_job_title: str
    salary_band: str
    top_skills_to_feature: list[str]


class MarketBrief(BaseModel):
    role: str
    location: str
    summary: str = Field(description="Two or three sentences describing this market")
    insights: list[Insight]
    recommendations: Recommendations
    hiring_outlook: Literal["Favourable", "Competitive", "Hard to fill"]
    outlook_reason: str
    run_notes: list[str]


class MarketAnalysis(BaseModel):
    market_narrative: str
    outlook: Literal["Favourable", "Competitive", "Hard to fill"]
    outlook_reason: str
    outlook_confidence: Literal["High", "Medium", "Low"]


class ScoutState(TypedDict, total=False):
    """Values persisted between graph nodes and across a clarification pause."""

    original_request: str
    request: dict
    is_clear: bool
    questions: list[str]
    clarification_answers: str
    intake_reason: str
    search_plan: dict
    postings: list[dict]
    search_attempt: int
    api_calls_used: int
    cache_hits: int
    excluded_irrelevant_postings: int
    use_cache: bool
    stop_search: bool
    search_notes: list[str]
    analysis: dict
    brief: dict
    brief_markdown: str
    error: str

