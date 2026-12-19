"""Verification and composition. The AI proposes; this module decides what is allowed through.

Stage 1  verify():  AI extraction -> only items with word-for-word quotes become Confirmed.
Stage 2  compose(): AI-written questions / checklist titles / overview are accepted only when they
                    point at real item ids and add no numbers that the request does not contain.
Confirmed items are never created or changed by Stage 2.
"""
import logging
import re
from dataclasses import dataclass, field

from .errors import AppError
from .providers import AIProvider
from .schemas import (
    AnalysisResult, BriefDraft, ChecklistItem, ConfirmedItem, LLMGenerated, LLMOutput, MissingItem,
    NeedsReviewItem, Question, Span, SuggestedFeature, UnclearItem, VagueTerm,ConflictItem
)
from .verifier import find_evidence

logger = logging.getLogger("briefready")

VAGUE_SEED = {
    "modern": r"modern", "simple": r"simple", "asap": r"asap|as soon as possible",
    "clean": r"clean", "quick": r"quick(?:ly)?", "fast": r"fast", "user-friendly": r"user[- ]friendly",
    "nice": r"nice", "professional": r"professional", "easy": r"easy", "sleek": r"sleek",
    "intuitive": r"intuitive", "beautiful": r"beautiful", "urgent": r"urgent", "soon": r"soon",
}
TIME_TERMS = {"asap", "quick", "fast", "urgent", "soon"}
VAGUE_WHY = "Subjective wording with no shared meaning"
MISSING_INFO = {  # field: (label, question, priority, reason)
    "deadline": ("Deadline", "What is the expected delivery date?", "high", "Defines the schedule and effort"),
    "pages": ("Number of pages", "How many pages are needed, and what are they?", "high", "Defines scope"),
    "features": ("Required features", "Which features are required (forms, login, payments)?", "high", "Drives technical complexity"),
    "content": ("Content provider", "Who will provide text and images?", "medium", "Affects timeline and cost"),
    "budget": ("Budget", "What is the budget range?", "medium", "Shapes the solution"),
    "completion": ("Definition of completion", "How will we know the work is complete?", "low", "Prevents endless revisions"),
}
# Rule-based suggestions, used only when the AI generation step is unavailable.
# (trigger in request, title, reason, "already mentioned" pattern)
_SUGGEST_RULES = [
    (r"shop|store|order|sell|product|menu|bakery|restaurant|cart", "Online payments", "Customers usually expect to pay online when ordering", r"payment|checkout|\bpay\b"),
    (r"shop|store|order|sell|product|menu|bakery|restaurant|cart", "Order confirmation emails", "Reassures customers that an order was received", r"confirmation"),
    (r"web|site|landing|portfolio|page", "Contact form", "Gives visitors an easy way to reach the business", r"contact|form"),
    (r"web|site|landing|portfolio|page", "Mobile-friendly layout", "Most visitors browse on phones", r"mobile|responsive"),
    (r"web|site|landing|portfolio|page", "Basic SEO setup", "Helps people find the site on search engines", r"seo|search engine"),
    (r"blog|article|news|post", "Admin area for editing posts", "Lets the client publish without a developer", r"admin|cms"),
    (r"login|account|member|user|sign", "Password reset flow", "Needed as soon as accounts exist", r"password"),
    (r"app|dashboard|platform|portal", "Role-based access", "Separates what different users can see", r"role|permission"),
    (r".", "Visitor analytics", "Shows how people actually use the product", r"analytics|tracking"),
]
_PRIO = {"high": 0, "medium": 1, "low": 2}
_NUM = re.compile(r"\d+(?:[.,]\d+)*")


def ungrounded_numbers(source: str, claim: str) -> list[str]:
    """Digits in `claim` that never appear in the request (a cheap invention detector)."""
    known = set(_NUM.findall(source))
    return [n for n in _NUM.findall(claim) if n not in known]


def _lead_in(text: str) -> str:
    """First sentence(s) of the request, skipping greetings like "Hi!" (at least ~25 characters)."""
    out = ""
    for sent in re.split(r"(?<=[.!?])\s+", text.strip()):
        out = f"{out} {sent}".strip()
        if len(out) >= 25:
            break
    return out[:240]


def _canon(term: str) -> str:
    for key, rx in VAGUE_SEED.items():
        if re.fullmatch(rx, term.strip(), re.I):
            return key
    return term.strip().casefold()


def _scan_vague(text: str) -> list[tuple[str, str, int, int]]:
    hits = []
    for key, rx in VAGUE_SEED.items():
        m = re.search(rf"(?<!\w)(?:{rx})(?!\w)", text, re.I)
        if m:
            hits.append((key, m.group(0), m.start(), m.end()))
    return hits


def _all_spans(text: str, term: str) -> list[Span]:
    return [Span(start=m.start(), end=m.end())
            for m in re.finditer(rf"(?<!\w){re.escape(term)}(?!\w)", text, re.I)]


@dataclass
class Verified:
    confirmed: list[ConfirmedItem] = field(default_factory=list)
    unclear: list[UnclearItem] = field(default_factory=list)
    missing: list[MissingItem] = field(default_factory=list)
    review: list[NeedsReviewItem] = field(default_factory=list)
    qtext: dict[str, str] = field(default_factory=dict)

    def payload(self) -> dict:
        """What the generation stage may see: verified items only."""
        return {
            "confirmed": [{"id": c.id, "statement": c.statement, "evidence": c.evidence} for c in self.confirmed],
            "unclear": [{"id": u.id, "term": u.term, "why": u.why} for u in self.unclear],
            "missing": [{"id": m.id, "field": m.field, "label": m.label} for m in self.missing],
        }


def verify(text: str, llm: LLMOutput) -> Verified:
    v = Verified()

    def to_review(kind, statement, claimed, reason):
        v.review.append(NeedsReviewItem(id=f"R{len(v.review) + 1}", kind=kind, statement=statement,
                                        claimed_evidence=claimed, reason=reason))

    seen: set[str] = set()
    for c in llm.confirmed:  # Assumption Guard
        key = c.statement.strip().casefold()
        if not key or key in seen:
            continue
        seen.add(key)
        m = find_evidence(text, c.evidence)
        if m is None:
            to_review("confirmed", c.statement, c.evidence, "Quote not found word for word in the request")
        elif ungrounded_numbers(text, c.statement):
            to_review("confirmed", c.statement, c.evidence, "Statement contains numbers not found in the request")
        else:
            v.confirmed.append(ConfirmedItem(id=f"C{len(v.confirmed) + 1}", category=c.category,
                                             statement=c.statement.strip(), evidence=m.text,
                                             evidence_start=m.start, evidence_end=m.end))

    for u in llm.unclear:
        key = _canon(u.term)
        if key in v.qtext:
            continue
        m = find_evidence(text, u.evidence)
        if m is None:
            to_review("unclear", u.term, u.evidence, "Quote not found word for word in the request")
            continue
        v.qtext[key] = u.suggested_question.strip()
        v.unclear.append(UnclearItem(id=f"U{len(v.unclear) + 1}", term=u.term.strip(), why=u.why.strip(),
                                     evidence=m.text, evidence_start=m.start, evidence_end=m.end))
    for key, word, start, end in _scan_vague(text):  # seed terms the model missed
        if key not in v.qtext:
            v.qtext[key] = ""
            v.unclear.append(UnclearItem(id=f"U{len(v.unclear) + 1}", term=word, why=VAGUE_WHY,
                                         evidence=text[start:end], evidence_start=start, evidence_end=end))

    cats = {c.category for c in v.confirmed}
    skip = ({"deadline"} if "date" in cats else set()) | ({"features"} if "feature" in cats else set())
    for mi in llm.missing:
        if mi.field in skip or any(x.field == mi.field for x in v.missing):
            continue
        label, _, _, reason = MISSING_INFO[mi.field]
        v.missing.append(MissingItem(id=f"M{len(v.missing) + 1}", field=mi.field, label=label,
                                     reason=mi.reason.strip() or reason))
    return v


def _suggestions(text: str, v: Verified, gen: LLMGenerated | None) -> list[SuggestedFeature]:
    """Unconfirmed ideas. Never mixed into Confirmed; AI ideas are dropped if they repeat a confirmed item or add numbers."""
    known = [c.statement.casefold() for c in v.confirmed] + [c.evidence.casefold() for c in v.confirmed]
    if gen is not None:
        cand = [(g.title.strip(), g.reason.strip()) for g in gen.suggested_features]
    else:
        cand = [(t, r) for trig, t, r, done in _SUGGEST_RULES
                if re.search(trig, text, re.I) and not re.search(done, text, re.I)]
    out: list[SuggestedFeature] = []
    for title, reason in cand:
        low = title.casefold()
        if not (3 <= len(title) <= 80) or ungrounded_numbers(text, f"{title} {reason}"):
            continue
        if any(low in k or (len(k) > 3 and k in low) for k in known) or any(low == o.title.casefold() for o in out):
            continue
        out.append(SuggestedFeature(id=f"S{len(out) + 1}", title=title, reason=reason[:200] or "Commonly useful for this kind of project"))
        if len(out) == 5:
            break
    return out

def _detect_conflicts(confirmed: list[ConfirmedItem]) -> list[ConflictItem]:
    """Detect a small set of explicit contradictions between verified requirements."""
    conflicts = []

    exact_pages = re.compile(
        r"\b(?:exactly\s+|(?:must|should)\s+have\s+(?:exactly\s+)?)"
        r"(\d+)\s+pages?\b",
        re.I,
    )

    restricted_access = re.compile(
        r"\bonly\s+(?:registered|logged[- ]in) users\b|"
        r"\blogin required\b|"
        r"\bmust log in\b",
        re.I,
    )

    public_access = re.compile(
        r"\banyone\b.{0,50}\bwithout logging in\b|"
        r"\bno login required\b|"
        r"\bpublic access\b",
        re.I,
    )

    for i, first in enumerate(confirmed):
        for second in confirmed[i + 1:]:
            a = first.statement
            b = second.statement

            # Contradictory exact page counts
            page_a = exact_pages.search(a)
            page_b = exact_pages.search(b)

            if page_a and page_b and page_a.group(1) != page_b.group(1):
                conflicts.append(ConflictItem(
                    id=f"CF{len(conflicts) + 1}",
                    requirement_ids=[first.id, second.id],
                    requirements=[a, b],
                    explanation=(
                        f"One requirement specifies exactly {page_a.group(1)} pages, "
                        f"while the other specifies exactly {page_b.group(1)} pages."
                    ),
                    question=(
                        f"Should the project have exactly {page_a.group(1)} "
                        f"or {page_b.group(1)} pages?"
                    ),
                ))
                continue

            # Restricted login access versus public access
            if (
                (restricted_access.search(a) and public_access.search(b))
                or (restricted_access.search(b) and public_access.search(a))
            ):
                conflicts.append(ConflictItem(
                    id=f"CF{len(conflicts) + 1}",
                    requirement_ids=[first.id, second.id],
                    requirements=[a, b],
                    explanation=(
                        "One requirement restricts access to logged-in users, "
                        "while the other requires public access without login."
                    ),
                    question=(
                        "Should this area be accessible only to logged-in users, "
                        "or should anyone be able to access it without logging in?"
                    ),
                ))

    return conflicts


def compose(text: str, v: Verified, gen: LLMGenerated | None = None) -> AnalysisResult:
    items = {i.id: i for i in [*v.unclear, *v.missing]}

    # Fallback wording for every item that needs a question.
    base: dict[str, tuple[str, str, str]] = {}
    for u in v.unclear:
        key = _canon(u.term)
        q = v.qtext.get(key) or (f"What exact date do you need “{u.term}” to mean?" if key in TIME_TERMS
                                 else f"What does “{u.term}” mean to you? Any examples you like?")
        base[u.id] = ("high" if key in TIME_TERMS else "medium", q, u.why)
    for m in v.missing:
        _, q, prio, reason = MISSING_INFO[m.field]
        base[m.id] = (prio, q, reason)

    ai_q: dict[str, tuple[str, str, str]] = {}
    ai_title: dict[str, str] = {}
    overview, source = _lead_in(text), "request"
    if gen:
        for g in gen.questions:
            t = g.text.strip()
            if g.ref_id in base and g.ref_id not in ai_q and 5 <= len(t) <= 300 and not ungrounded_numbers(text, t):
                ai_q[g.ref_id] = (g.priority, t, g.reason.strip()[:160] or base[g.ref_id][2])
        for g in gen.checklist:
            t = g.title.strip()
            if g.ref_id in items and g.ref_id not in ai_title and 3 <= len(t) <= 120 and not ungrounded_numbers(text, t):
                ai_title[g.ref_id] = t
        o = gen.overview.strip()
        if 10 <= len(o) <= 400 and not ungrounded_numbers(text, o):
            overview, source = o, "ai"

    drafts = sorted(((ai_q.get(rid) or base[rid]) + (rid,) for rid in base), key=lambda d: _PRIO[d[0]])
    questions = []
    for i, (prio, q, reason, rid) in enumerate(drafts, 1):
        items[rid].question_id = f"Q{i}"
        questions.append(Question(id=f"Q{i}", priority=prio, text=q, reason=reason))

    vague = [VagueTerm(term=u.term, spans=_all_spans(text, u.term) or
                       [Span(start=u.evidence_start, end=u.evidence_end)]) for u in v.unclear]

    # Confirmed checklist rows always use the verified statement; AI only words the to-clarify rows.
    checklist = [ChecklistItem(id="", title=c.statement, status="confirmed", source_id=c.id)
                 for c in v.confirmed if c.category in ("deliverable", "feature")]
    checklist += [ChecklistItem(id="", title=ai_title.get(m.id) or f"Clarify: {m.label}",
                                status="to_clarify", source_id=m.id) for m in v.missing]
    checklist += [ChecklistItem(id="", title=ai_title.get(u.id) or f"Clarify: “{u.term}”",
                                status="to_clarify", source_id=u.id) for u in v.unclear]
    for i, item in enumerate(checklist, 1):
        item.id = f"K{i}"

    def by(cat):
        return [c.statement for c in v.confirmed if c.category == cat]

    sugg = _suggestions(text, v, gen)
  conflicts = _detect_conflicts(v.confirmed)
    brief = BriefDraft(
        overview=overview, overview_source=source, deliverables=by("deliverable"), features=by("feature"),
        constraints=by("constraint") + by("other"), dates=by("date"), responsibilities=by("responsibility"),
        open_items=[f"“{u.term}”: {u.why}" for u in v.unclear] + [m.label for m in v.missing],
        suggested_features=[f"{s.title}: {s.reason}" for s in sugg],
    )
    return AnalysisResult(confirmed=v.confirmed, unclear=v.unclear, missing=v.missing, vague_terms=vague,
                          needs_review=v.review,conflicts=conflicts,suggested_features=sugg, questions=questions, checklist=checklist, brief=brief)


def build_result(text: str, llm: LLMOutput, gen: LLMGenerated | None = None) -> AnalysisResult:
    return compose(text, verify(text, llm), gen)


_NO_RETRY = {"AI_AUTH_FAILED", "AI_NOT_CONFIGURED"}


async def _with_retry(make_call):
    last: AppError | None = None
    for _ in range(2):
        try:
            return await make_call()
        except AppError as err:
            last = err
            if err.code in _NO_RETRY:
                break
    raise last  # type: ignore[misc]


async def run_analysis(text: str, provider: AIProvider) -> tuple[AnalysisResult, str]:
    """Returns (result, generation) where generation is "ai" or "fallback".

    Extraction failure is an error (nothing trustworthy to show). Generation failure is not:
    the verified analysis is still returned, with deterministic questions and checklist wording.
    """
    llm = await _with_retry(lambda: provider.extract(text))
    v = verify(text, llm)
    try:
        gen = await _with_retry(lambda: provider.generate(text, v.payload()))
    except AppError as err:
        logger.warning("generation stage failed (%s); using fallback wording", err.code)
        return compose(text, v, None), "fallback"
    return compose(text, v, gen), "ai"
