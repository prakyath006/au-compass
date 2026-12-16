from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import UUID4, BaseModel, ConfigDict, Field

from app.banking import Assessment, Execution

MAX_QUERY_LENGTH = 500
Mode = Literal["fixture", "live", "deterministic-only"]


class QueryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    query: str = Field(min_length=1, max_length=MAX_QUERY_LENGTH)
    session_id: UUID4 | None = None
    language: Literal["auto", "en", "hi", "hinglish"] = "auto"
    intent: Literal["information", "eligibility", "comparison", "fee", "discovery"] | None = None
    assessment: Assessment | None = None


class Citation(BaseModel):
    id: str
    url: str
    title: str
    excerpt: str
    source_version: str
    locator: str
    checked_at: datetime


class Claim(BaseModel):
    text: str
    citation_ids: list[str]
    kind: Literal["informational"] = "informational"


class Escalation(BaseModel):
    label: str
    url: str


class ProductMatch(BaseModel):
    product: str
    satisfied: list[str]
    unsatisfied: list[str]
    unknown: list[str]
    citation_ids: list[str]


class QueryResponse(BaseModel):
    request_id: str
    session_id: UUID
    status: Literal["answered", "clarification", "partial", "abstained", "escalated", "unavailable"]
    answer: str
    language: Literal["en", "hi", "hinglish"] = "en"
    citations: list[Citation] = Field(default_factory=list)
    claims: list[Claim] = Field(default_factory=list)
    clarification: str | None = None
    escalation: Escalation | None = None
    product_matches: list[ProductMatch] = Field(default_factory=list)
    execution_traces: list[Execution] = Field(default_factory=list)
    knowledge_release: str | None = None
    answer_ref: UUID | None = None
    suggested_followups: list[str] = Field(default_factory=list)
    mode: Mode
    latency_ms: int = Field(ge=0)


class FeedbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    session_id: UUID4
    answer_ref: UUID4
    rating: Literal["helpful", "not_helpful"]
    reason: Literal[
        "none",
        "outdated_information",
        "did_not_address_question",
        "source_or_citation_issue",
        "other",
    ] = "none"


class Readiness(BaseModel):
    status: Literal["ready", "unavailable"]
    mode: Mode
    database: Literal["ready", "unavailable", "not_checked"]
    knowledge_release: str | None = None
    reason: str | None = None
