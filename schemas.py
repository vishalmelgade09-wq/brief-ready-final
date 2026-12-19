from typing import Literal

from pydantic import BaseModel, Field

Priority = Literal["high", "medium", "low"]
Category = Literal["deliverable", "feature", "constraint", "date", "responsibility", "other"]
MissingField = Literal["pages", "features", "content", "deadline", "budget", "completion"]


# ---------- What the AI provider must return (validated before use) ----------
class LLMConfirmed(BaseModel):
    category: Category
    statement: str
    evidence: str  # must be copied word for word from the request


class LLMUnclear(BaseModel):
    term: str
    why: str
    evidence: str
    suggested_question: str


class LLMMissing(BaseModel):
    field: MissingField
    reason: str


class LLMOutput(BaseModel):
    confirmed: list[LLMConfirmed]
    unclear: list[LLMUnclear]
    missing: list[LLMMissing]


class LLMGenQuestion(BaseModel):
    ref_id: str  # id of the Unclear (U#) or Missing (M#) item this question resolves
    priority: Priority
    text: str
    reason: str


class LLMGenChecklist(BaseModel):
    ref_id: str  # id of an Unclear (U#) or Missing (M#) item
    title: str


class LLMGenSuggestion(BaseModel):
    title: str
    reason: str


class LLMGenerated(BaseModel):
    overview: str
    questions: list[LLMGenQuestion]
    checklist: list[LLMGenChecklist]
    suggested_features: list[LLMGenSuggestion]


# ---------- API request models ----------
class AnalyzeRequest(BaseModel):
    text: str
    consent: bool


class VerifyRequest(BaseModel):
    text: str = Field(max_length=20000)
    quotes: list[str] = Field(min_length=1, max_length=50)


# ---------- API response models ----------
class ConfirmedItem(BaseModel):
    id: str
    category: Category
    statement: str
    evidence: str  # verified, exact text from the request
    evidence_start: int
    evidence_end: int


class UnclearItem(BaseModel):
    id: str
    term: str
    why: str
    evidence: str
    evidence_start: int
    evidence_end: int
    question_id: str | None = None


class MissingItem(BaseModel):
    id: str
    field: MissingField
    label: str
    reason: str
    question_id: str | None = None


class NeedsReviewItem(BaseModel):
    id: str
    kind: Literal["confirmed", "unclear"]
    statement: str
    claimed_evidence: str
    reason: str

class ConflictItem(BaseModel):
    id: str
    requirement_ids: list[str]
    requirements: list[str]
    explanation: str
    question: str


class Span(BaseModel):
    start: int
    end: int


class VagueTerm(BaseModel):
    term: str
    spans: list[Span]


class SuggestedFeature(BaseModel):
    id: str
    title: str
    reason: str
    status: Literal["unconfirmed"] = "unconfirmed"  # never part of the confirmed requirements


class Question(BaseModel):
    id: str
    priority: Priority
    text: str
    reason: str


class ChecklistItem(BaseModel):
    id: str
    title: str
    status: Literal["confirmed", "to_clarify"]
    source_id: str


class BriefDraft(BaseModel):
    status: Literal["draft"] = "draft"
    overview: str
    overview_source: Literal["ai", "request"] = "request"
    deliverables: list[str]
    features: list[str]
    constraints: list[str]
    dates: list[str]
    responsibilities: list[str]
    open_items: list[str]
    suggested_features: list[str] = []  # unconfirmed ideas, kept apart from requirements


class AnalysisResult(BaseModel):
    confirmed: list[ConfirmedItem]
    unclear: list[UnclearItem]
    missing: list[MissingItem]
    vague_terms: list[VagueTerm]
    needs_review: list[NeedsReviewItem]
    conflicts: list[ConflictItem] = []
    suggested_features: list[SuggestedFeature]
    questions: list[Question]
    checklist: list[ChecklistItem]
    brief: BriefDraft
    


class Meta(BaseModel):
    request_id: str | None
    provider: str
    model: str
    processing_ms: int
    input_chars: int
    generation: Literal["ai", "fallback"] = "fallback"
    disclaimer: str = "Draft: verify with the client."


class AnalyzeResponse(BaseModel):
    success: Literal[True] = True
    data: AnalysisResult
    meta: Meta


class QuoteCheck(BaseModel):
    quote: str
    verified: bool
    start: int | None = None
    end: int | None = None
    matched_text: str | None = None


class VerifyResponse(BaseModel):
    success: Literal[True] = True
    results: list[QuoteCheck]


class ErrorBody(BaseModel):
    code: str
    message: str
    details: list[dict] = []
    request_id: str | None = None


class ErrorEnvelope(BaseModel):
    success: Literal[False] = False
    error: ErrorBody
