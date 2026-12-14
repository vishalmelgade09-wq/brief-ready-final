import logging
import re
import time

from fastapi import APIRouter, Depends, Request

from .analyzer import run_analysis
from .errors import AppError
from .schemas import AnalyzeRequest, AnalyzeResponse, Meta, QuoteCheck, VerifyRequest, VerifyResponse
from .verifier import find_evidence

logger = logging.getLogger("briefready")
router = APIRouter(prefix="/api")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


async def enforce_rate_limit(request: Request) -> None:
    ip = request.client.host if request.client else "unknown"
    request.app.state.limiter.check(ip)


async def enforce_verify_rate_limit(request: Request) -> None:
    ip = request.client.host if request.client else "unknown"
    request.app.state.verify_limiter.check(ip)


def _check_text(text: str, settings) -> None:
    n = len(text.strip())
    problem = None
    if n < settings.min_input_chars:
        problem = f"Request is too short (minimum {settings.min_input_chars} characters)."
    elif len(text) > settings.max_input_chars:
        problem = f"Request is too long (maximum {settings.max_input_chars} characters)."
    elif _CONTROL.search(text):
        problem = "Request contains unsupported control characters."
    if problem:
        raise AppError("VALIDATION_ERROR", problem, 422, details=[{"field": "text", "message": problem}])


@router.get("/health")
async def health(request: Request):
    p = request.app.state.provider
    return {"status": "ok", "app": "BriefReady", "provider": p.name if p else None, "ai_configured": p is not None,
            "limits": {"min_chars": request.app.state.settings.min_input_chars,
                       "max_chars": request.app.state.settings.max_input_chars}}


@router.post("/analyze", response_model=AnalyzeResponse)
async def analyze(body: AnalyzeRequest, request: Request, _: None = Depends(enforce_rate_limit)):
    settings = request.app.state.settings
    if not body.consent:
        raise AppError("CONSENT_REQUIRED", "Consent to AI processing is required before analysis.", 400)
    _check_text(body.text, settings)
    provider = request.app.state.provider
    if provider is None:
        raise AppError("AI_NOT_CONFIGURED", "The AI provider is not configured on the server.", 503)

    start = time.perf_counter()
    result, generation = await run_analysis(body.text, provider)
    ms = int((time.perf_counter() - start) * 1000)
    rid = getattr(request.state, "request_id", None)
    # Log sizes only, never the request content.
    logger.info("analyze ok request_id=%s chars=%d confirmed=%d unclear=%d missing=%d review=%d generation=%s ms=%d",
                rid, len(body.text), len(result.confirmed), len(result.unclear), len(result.missing),
                len(result.needs_review), generation, ms)
    return AnalyzeResponse(data=result, meta=Meta(request_id=rid, provider=provider.name,
                                                  model=provider.model, processing_ms=ms,
                                                  input_chars=len(body.text),
                                                  generation=generation))


@router.post("/verify-evidence", response_model=VerifyResponse)
async def verify_evidence(body: VerifyRequest, _: None = Depends(enforce_verify_rate_limit)):
    """Re-check quotes against the original text, e.g. after the user edits an item."""
    out = []
    for q in body.quotes:
        m = find_evidence(body.text, q)
        out.append(QuoteCheck(quote=q, verified=m is not None, start=m.start if m else None,
                              end=m.end if m else None, matched_text=m.text if m else None))
    return VerifyResponse(results=out)
