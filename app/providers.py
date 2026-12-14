"""AI providers. All model access lives here so the provider can be swapped."""
import asyncio
import re
from typing import Protocol, TypeVar

from pydantic import BaseModel, ValidationError

from .config import Settings
from .errors import AppError
from .prompts import GEN_SYSTEM_PROMPT, SYSTEM_PROMPT, build_generation_prompt, build_user_prompt
from .schemas import LLMConfirmed, LLMGenerated, LLMMissing, LLMOutput

T = TypeVar("T", bound=BaseModel)


class AIProvider(Protocol):
    name: str
    model: str

    async def extract(self, text: str) -> LLMOutput: ...

    async def generate(self, text: str, verified: dict) -> LLMGenerated: ...


def _strip_fences(raw: str) -> str:
    return re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip())


class GeminiProvider:
    """Two calls per analysis: `extract` (classify + quote) and `generate` (brief, checklist, questions, suggestions).

    The model name is configurable. If Google reports that a model does not exist (404), the
    fallback models are tried in order and the one that works is remembered.
    """

    name = "gemini"

    def __init__(self, api_key: str, model: str, timeout: float, client=None, fallbacks: list[str] | None = None):
        self.model = model
        self._models = [model] + [m for m in (fallbacks or []) if m != model]
        self._timeout = timeout
        if client is None:
            from google import genai  # lazy: mock mode needs no SDK

            client = genai.Client(api_key=api_key)
        self._client = client

    async def _call(self, system: str, prompt: str, schema: type[T]) -> T:
        from google.genai import errors, types

        config = types.GenerateContentConfig(
            system_instruction=system, temperature=0.1,
            response_mime_type="application/json", response_schema=schema,
        )
        resp = None
        for model in list(self._models):
            try:
                resp = await asyncio.wait_for(
                    self._client.aio.models.generate_content(model=model, contents=prompt, config=config),
                    timeout=self._timeout,
                )
            except asyncio.TimeoutError as exc:
                raise AppError("AI_UNAVAILABLE", "The AI service timed out.", 504) from exc
            except errors.APIError as exc:  # never log or echo request text
                if exc.code == 404:  # model name unknown to this API key: try the next one
                    continue
                if exc.code in (401, 403):
                    raise AppError("AI_AUTH_FAILED", "The server's AI credentials were rejected.", 502) from exc
                if exc.code == 429:
                    raise AppError("AI_QUOTA_EXCEEDED", "The AI service is busy. Please try again shortly.", 503,
                                   headers={"Retry-After": "30"}) from exc
                raise AppError("AI_UNAVAILABLE", "The AI service is unavailable.", 502) from exc
            except Exception as exc:
                raise AppError("AI_UNAVAILABLE", "The AI service is unavailable.", 502) from exc
            if model != self._models[0]:  # remember the model that works
                self._models.remove(model)
                self._models.insert(0, model)
            self.model = model
            break
        else:
            raise AppError("AI_MODEL_NOT_FOUND", "None of the configured Gemini models are available to this API key. "
                           "Set GEMINI_MODEL in backend/.env (run: python -m scripts.list_models).", 502)

        raw = getattr(resp, "text", None)
        if not raw:  # blocked or empty response
            raise AppError("AI_INVALID_OUTPUT", "The AI returned no usable response.", 502)
        try:
            return schema.model_validate_json(_strip_fences(raw))
        except (ValidationError, ValueError) as exc:
            raise AppError("AI_INVALID_OUTPUT", "The AI returned an invalid response.", 502) from exc

    async def extract(self, text: str) -> LLMOutput:
        return await self._call(SYSTEM_PROMPT, build_user_prompt(text), LLMOutput)

    async def generate(self, text: str, verified: dict) -> LLMGenerated:
        return await self._call(GEN_SYSTEM_PROMPT, build_generation_prompt(text, verified), LLMGenerated)


_ACTION = re.compile(r"\b(?:build|create|develop|make|need|want|include|add|design)\b[^.!?\n]*", re.I)
_FEATURE = re.compile(r"\b(?:login|payment|form|search|booking|cart|blog|admin)\b", re.I)
_COVERED = {
    "pages": re.compile(r"\b(?:\d+|one|two|three|four|five)\s+pages?\b", re.I),
    "features": _FEATURE,
    "content": re.compile(r"\b(?:logo|content|copy|photos?|images?)\b", re.I),
    "deadline": re.compile(r"\b\d+\s*(?:days?|weeks?|months?)\b|\bby\s+\w+day\b|\b\d{1,2}\s*(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)", re.I),
    "budget": re.compile(r"₹|\$|\b(?:budget|rs\.?|inr|usd|price)\b", re.I),
    "completion": re.compile(r"\b(?:done when|acceptance|sign.?off)\b", re.I),
}


class MockProvider:
    """Rule-based stand-in so the frontend can be tested without an API key. Not real AI."""

    name = "mock"
    model = "rule-based"

    async def extract(self, text: str) -> LLMOutput:
        confirmed = []
        for m in _ACTION.finditer(text):
            clause = m.group(0).strip()  # still an exact substring of the request
            cat = "feature" if _FEATURE.search(clause) else "deliverable"
            confirmed.append(LLMConfirmed(category=cat, statement=f"Client wants: {clause}", evidence=clause))
        missing = [LLMMissing(field=f, reason="Not addressed in the request")
                   for f, rx in _COVERED.items() if not rx.search(text)]
        return LLMOutput(confirmed=confirmed, unclear=[], missing=missing)

    async def generate(self, text: str, verified: dict) -> LLMGenerated:
        raise AppError("AI_UNAVAILABLE", "The mock provider has no generation step.", 502)


def build_provider(settings: Settings) -> AIProvider | None:
    mode = settings.ai_provider.strip().lower()
    if mode == "mock":
        return MockProvider()
    if mode in ("gemini", "auto"):
        if settings.gemini_api_key.strip():
            return GeminiProvider(settings.gemini_api_key.strip(), settings.gemini_model,
                                  settings.ai_timeout_seconds, fallbacks=settings.fallback_models)
        return MockProvider() if mode == "auto" else None  # explicit "gemini" without a key -> 503
    raise ValueError(f"Unknown AI_PROVIDER '{settings.ai_provider}' (use auto, gemini or mock)")
