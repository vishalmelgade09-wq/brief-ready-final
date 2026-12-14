import pytest
from fastapi.testclient import TestClient

from app.analyzer import build_result
from app.config import Settings
from app.main import create_app
from app.schemas import LLMConfirmed, LLMMissing, LLMOutput, LLMUnclear


def make_client(**kw):
    s = Settings(ai_provider="mock", _env_file=None, **kw)
    return TestClient(create_app(s), raise_server_exceptions=False)


@pytest.fixture
def client():
    return make_client()


def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200 and r.json()["provider"] == "mock"
    assert "x-request-id" in r.headers


def test_analyze_example_from_proposal(client):
    r = client.post("/api/analyze", json={"text": "Build a modern website quickly.", "consent": True})
    assert r.status_code == 200
    d = r.json()["data"]
    assert d["confirmed"][0]["evidence"] in "Build a modern website quickly."
    assert {u["term"].lower() for u in d["unclear"]} == {"modern", "quickly"}
    assert {m["field"] for m in d["missing"]} >= {"pages", "deadline", "content", "features"}
    assert d["questions"][0]["priority"] == "high"
    assert d["brief"]["status"] == "draft"
    assert r.json()["meta"]["disclaimer"].startswith("Draft")


def test_consent_required(client):
    r = client.post("/api/analyze", json={"text": "Build a website please", "consent": False})
    assert r.status_code == 400 and r.json()["error"]["code"] == "CONSENT_REQUIRED"


def test_validation_errors_do_not_echo_input(client):
    r = client.post("/api/analyze", json={"text": "short", "consent": True})
    assert r.status_code == 422 and r.json()["error"]["code"] == "VALIDATION_ERROR"
    r = client.post("/api/analyze", json={"text": 123, "consent": "maybe-secret"})
    assert r.status_code == 422 and "maybe-secret" not in r.text
    r = client.post("/api/analyze", json={"text": "x" * 3001, "consent": True})
    assert r.status_code == 422


def test_rate_limit():
    c = make_client(rate_limit_requests=2)
    body = {"text": "Build a website for me", "consent": True}
    assert [c.post("/api/analyze", json=body).status_code for _ in range(3)] == [200, 200, 429]
    assert "retry-after" in c.post("/api/analyze", json=body).headers


def test_verify_evidence_endpoint(client):
    r = client.post("/api/verify-evidence", json={"text": "Need a blog", "quotes": ["a blog", "a shop"]})
    assert [x["verified"] for x in r.json()["results"]] == [True, False]


def test_unconfigured_provider_returns_503():
    c = TestClient(create_app(Settings(ai_provider="gemini", gemini_api_key="", _env_file=None)))
    r = c.post("/api/analyze", json={"text": "Build a website please", "consent": True})
    assert r.status_code == 503 and r.json()["error"]["code"] == "AI_NOT_CONFIGURED"


def test_hallucinated_quotes_go_to_needs_review():
    text = "Build a modern website quickly."
    llm = LLMOutput(
        confirmed=[LLMConfirmed(category="feature", statement="Needs a contact form", evidence="contact form"),
                   LLMConfirmed(category="deliverable", statement="Website", evidence="Build a modern website")],
        unclear=[LLMUnclear(term="modern", why="Style undefined", evidence="modern", suggested_question="Which style?")],
        missing=[LLMMissing(field="deadline", reason="No date")],
    )
    d = build_result(text, llm)
    assert [c.statement for c in d.confirmed] == ["Website"]
    assert d.needs_review[0].statement == "Needs a contact form"
    assert any(q.text == "Which style?" for q in d.questions)
    assert all(c.evidence in text for c in d.confirmed)


# ---------------- Gemini integration (stubbed SDK client, no network) ----------------
import asyncio
import json
from types import SimpleNamespace

from google.genai import errors

from app.analyzer import run_analysis, ungrounded_numbers
from app.errors import AppError
from app.providers import GeminiProvider
from app.schemas import LLMGenerated

TEXT = "Need a shop site with 5 pages. Logo is ready. Make it look nice, ASAP."
EXTRACT = {
    "confirmed": [
        {"category": "deliverable", "statement": "A shop website is needed", "evidence": "a shop site"},
        {"category": "constraint", "statement": "The site has 5 pages", "evidence": "5 pages"},
        {"category": "feature", "statement": "Online payments", "evidence": "accept card payments"},  # invented
        {"category": "constraint", "statement": "Budget is 50000", "evidence": "Logo is ready"},      # bad number
    ],
    "unclear": [{"term": "nice", "why": "Style is subjective", "evidence": "look nice",
                 "suggested_question": "What does a nice look mean to you?"}],
    "missing": [{"field": "budget", "reason": "No budget mentioned"}, {"field": "pages", "reason": "x"}],
}
GENERATED = {
    "overview": "The client wants a shop website with 5 pages and has a logo ready.",
    "questions": [
        {"ref_id": "U1", "priority": "medium", "text": "Could you share two sites whose look you like?", "reason": "Sets style"},
        {"ref_id": "M1", "priority": "high", "text": "Do you have a budget in mind?", "reason": "Shapes solution"},
        {"ref_id": "X9", "priority": "high", "text": "Question for an id that does not exist", "reason": "bad ref"},
    ],
    "checklist": [{"ref_id": "M1", "title": "Confirm budget range"}],
    "suggested_features": [
        {"title": "Online payments", "reason": "Shops usually take orders online"},
        {"title": "Contact form", "reason": "Easy way to reach the shop"},
        {"title": "Shop website", "reason": "repeats a confirmed item"},
        {"title": "Loyalty program for 500 customers", "reason": "invents a number"},
    ],
}


class StubClient:
    def __init__(self, replies):
        self.replies, self.calls = list(replies), 0
        self.aio = SimpleNamespace(models=self)

    async def generate_content(self, **kw):
        self.calls += 1
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return SimpleNamespace(text=r if isinstance(r, str) else json.dumps(r))


def gemini(replies):
    stub = StubClient(replies)
    return GeminiProvider("k", "m", 5, client=stub), stub


def test_two_stage_analysis_never_confirms_invented_items():
    p, stub = gemini([EXTRACT, GENERATED])
    result, generation = asyncio.run(run_analysis(TEXT, p))
    assert generation == "ai" and stub.calls == 2
    assert [c.statement for c in result.confirmed] == ["A shop website is needed", "The site has 5 pages"]
    assert all(c.evidence in TEXT for c in result.confirmed)
    reasons = {r.statement: r.reason for r in result.needs_review}
    assert "Online payments" in reasons and "Budget is 50000" in reasons
    qs = {q.text for q in result.questions}
    assert "Could you share two sites whose look you like?" in qs and "Do you have a budget in mind?" in qs
    assert "Question for an id that does not exist" not in qs
    assert len(result.questions) == len(result.unclear) + len(result.missing)  # every gap has a question
    assert result.brief.overview_source == "ai"
    assert any(c.title == "Confirm budget range" for c in result.checklist)


def test_generation_failure_falls_back_but_keeps_verified_analysis():
    p, stub = gemini([EXTRACT, "not json", "still not json"])
    result, generation = asyncio.run(run_analysis(TEXT, p))
    assert generation == "fallback" and stub.calls == 3  # extract + generate + one retry
    assert len(result.confirmed) == 2 and result.questions and result.brief.overview_source == "request"


def test_extraction_retries_once_then_errors():
    p, stub = gemini(["garbage", "garbage"])
    with pytest.raises(AppError) as e:
        asyncio.run(run_analysis(TEXT, p))
    assert e.value.code == "AI_INVALID_OUTPUT" and stub.calls == 2


def test_overview_with_invented_number_is_rejected():
    bad = {**GENERATED, "overview": "A shop website with 12 pages."}
    p, _ = gemini([EXTRACT, bad])
    result, generation = asyncio.run(run_analysis(TEXT, p))
    assert generation == "ai" and result.brief.overview_source == "request"
    assert ungrounded_numbers(TEXT, "12 pages and 5 pages") == ["12"]


@pytest.mark.parametrize("code,expected", [(401, "AI_AUTH_FAILED"), (429, "AI_QUOTA_EXCEEDED"), (500, "AI_UNAVAILABLE")])
def test_sdk_errors_are_mapped(code, expected):
    p, stub = gemini([errors.APIError(code, {"error": {"message": "x"}})] * 2)
    with pytest.raises(AppError) as e:
        asyncio.run(p.extract(TEXT))
    assert e.value.code == expected
    assert "x" not in e.value.message


def test_auth_failure_is_not_retried():
    p, stub = gemini([errors.APIError(401, {})] * 2)
    with pytest.raises(AppError):
        asyncio.run(run_analysis(TEXT, p))
    assert stub.calls == 1


def test_end_to_end_through_http_with_gemini_provider(monkeypatch):
    p, _ = gemini([EXTRACT, GENERATED])
    app = create_app(Settings(ai_provider="mock", _env_file=None))
    app.state.provider = p
    r = TestClient(app).post("/api/analyze", json={"text": TEXT, "consent": True})
    assert r.status_code == 200
    assert r.json()["meta"]["generation"] == "ai" and r.json()["meta"]["provider"] == "gemini"


# ---------------- frontend integration (CORS, limiter split, overview fallback) ----------------
def test_overview_fallback_skips_greeting():
    r = make_client().post("/api/analyze", json={"text": "Hi! We need a simple website for our bakery shop.", "consent": True})
    assert r.json()["data"]["brief"]["overview"].startswith("Hi! We need")


def test_cors_preflight_allows_local_frontend_only():
    c = make_client()
    ok = c.options("/api/analyze", headers={"Origin": "http://localhost:5173", "Access-Control-Request-Method": "POST",
                                            "Access-Control-Request-Headers": "content-type"})
    assert ok.status_code == 200 and ok.headers["access-control-allow-origin"] == "http://localhost:5173"
    bad = c.options("/api/analyze", headers={"Origin": "http://evil.example", "Access-Control-Request-Method": "POST"})
    assert "access-control-allow-origin" not in bad.headers
    r = c.post("/api/analyze", json={"text": "Build a website please", "consent": True}, headers={"Origin": "http://127.0.0.1:5173"})
    assert r.headers["access-control-allow-origin"] == "http://127.0.0.1:5173"
    assert "x-request-id" in r.headers["access-control-expose-headers"].lower()


def test_verify_has_its_own_rate_limit():
    c = make_client(rate_limit_requests=1, verify_rate_limit_requests=5)
    c.post("/api/analyze", json={"text": "Build a website please", "consent": True})
    assert c.post("/api/analyze", json={"text": "Build a website please", "consent": True}).status_code == 429
    assert c.post("/api/verify-evidence", json={"text": "Need a blog", "quotes": ["a blog"]}).status_code == 200


# ---------------- suggestions, model fallback, serving the site ----------------
def test_suggestions_are_unconfirmed_and_filtered():
    p, _ = gemini([EXTRACT, GENERATED])
    result, _ = asyncio.run(run_analysis(TEXT, p))
    titles = [s.title for s in result.suggested_features]
    assert titles == ["Online payments", "Contact form"]  # duplicate of a confirmed item and invented number dropped
    assert all(s.status == "unconfirmed" for s in result.suggested_features)
    assert not any(t in [c.statement for c in result.confirmed] for t in titles)
    assert any("Online payments" in x for x in result.brief.suggested_features)


def test_fallback_suggestions_without_ai():
    r = make_client().post("/api/analyze", json={"text": "Build a modern website quickly.", "consent": True}).json()
    sug = [s["title"] for s in r["data"]["suggested_features"]]
    assert "Contact form" in sug and all(s["status"] == "unconfirmed" for s in r["data"]["suggested_features"])


def test_unknown_model_falls_back_to_next_and_is_remembered():
    stub = StubClient([errors.APIError(404, {}), EXTRACT, GENERATED])
    seen = []
    orig = stub.generate_content

    async def spy(**kw):
        seen.append(kw["model"])
        return await orig(**kw)

    stub.generate_content = spy
    p = GeminiProvider("k", "bad-model", 5, client=stub, fallbacks=["good-model"])
    asyncio.run(run_analysis(TEXT, p))
    assert seen[:2] == ["bad-model", "good-model"] and p.model == "good-model" and seen[2] == "good-model"


def test_all_models_missing_gives_clear_error():
    stub = StubClient([errors.APIError(404, {})] * 4)
    p = GeminiProvider("k", "a", 5, client=stub, fallbacks=["b"])
    with pytest.raises(AppError) as e:
        asyncio.run(p.extract(TEXT))
    assert e.value.code == "AI_MODEL_NOT_FOUND"


def test_auto_provider_picks_mock_without_key_and_gemini_with_key():
    from app.providers import build_provider
    assert build_provider(Settings(ai_provider="auto", gemini_api_key="", _env_file=None)).name == "mock"
    assert build_provider(Settings(ai_provider="auto", gemini_api_key="abc", _env_file=None)).name == "gemini"


def test_website_is_served_by_the_backend():
    c = make_client()
    page = c.get("/")
    assert page.status_code == 200 and "BriefReady" in page.text and "text/html" in page.headers["content-type"]
    assert c.get("/config.js").status_code == 200
    assert c.get("/api/health").json()["app"] == "BriefReady"
    assert c.get("/api/nope").status_code == 404
