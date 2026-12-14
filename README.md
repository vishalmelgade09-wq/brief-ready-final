# BriefReady API (FastAPI)

Turns a pasted client request into a verified draft brief. Every Confirmed item carries a quote that the server has checked word for word against the original text.

## Run
See the top-level README (use `start_briefready.bat`, or `python run_dev.py`). Manual run:
```bash
cd backend
pip install -r requirements-dev.txt
cp .env.example .env     # add GEMINI_API_KEY
uvicorn app.main:app --reload   # website + API at http://localhost:8000, docs at /docs
pytest
```

## Endpoints
| Method | Path | Purpose |
|---|---|---|
| GET | `/api/health` | Status, active provider, input limits |
| POST | `/api/analyze` | `{ "text": "...", "consent": true }` → analysis |
| POST | `/api/verify-evidence` | `{ "text": "...", "quotes": ["..."] }` → which quotes exist verbatim |

### Success: `POST /api/analyze`
```json
{ "success": true,
  "data": { "confirmed": [{"id":"C1","category":"deliverable","statement":"...","evidence":"Build a modern website","evidence_start":0,"evidence_end":22}],
            "unclear": [{"id":"U1","term":"modern","why":"...","evidence":"modern","evidence_start":8,"evidence_end":14,"question_id":"Q2"}],
            "missing": [{"id":"M1","field":"deadline","label":"Deadline","reason":"...","question_id":"Q1"}],
            "vague_terms": [{"term":"modern","spans":[{"start":8,"end":14}]}],
            "needs_review": [], "questions": [{"id":"Q1","priority":"high","text":"...","reason":"..."}],
            "checklist": [{"id":"K1","title":"...","status":"confirmed","source_id":"C1"}],
            "brief": {"status":"draft","overview":"...","deliverables":[],"features":[],"constraints":[],"dates":[],"responsibilities":[],"open_items":[]} },
  "meta": {"request_id":"...","provider":"gemini","model":"...","processing_ms":900,"input_chars":31,"disclaimer":"Draft: verify with the client."} }
```
`evidence_start/end` are character offsets into the exact `text` you sent, so the UI can highlight quotes.

### Errors (one shape for all)
```json
{ "success": false, "error": { "code": "VALIDATION_ERROR", "message": "...", "details": [{"field":"text","message":"..."}], "request_id": "..." } }
```
| Code | HTTP | Meaning |
|---|---|---|
| `VALIDATION_ERROR` | 422 | Bad body, text too short/long, control characters |
| `CONSENT_REQUIRED` | 400 | `consent` is not true |
| `PAYLOAD_TOO_LARGE` | 413 | Body over the size cap |
| `RATE_LIMITED` | 429 | Includes `Retry-After` header |
| `AI_NOT_CONFIGURED` | 503 | No API key / provider set |
| `AI_UNAVAILABLE` | 502/504 | Provider failed or timed out (retried once) |
| `AI_AUTH_FAILED` | 502 | Server's Gemini key rejected (not retried) |
| `AI_QUOTA_EXCEEDED` | 503 | Gemini rate/quota limit, with `Retry-After` |
| `AI_INVALID_OUTPUT` | 502 | Output failed schema validation twice |
| `INTERNAL_ERROR` | 500 | Unexpected; details are never exposed |

## Gemini integration (two AI calls per analysis)
1. **Extract** (`GeminiProvider.extract`): the model classifies the request into confirmed / unclear / missing and must quote evidence. Output is forced to a JSON schema (`response_schema`), parsed, and validated by Pydantic.
2. **Verify** (`analyzer.verify`, no AI): the server decides what is allowed to be Confirmed (see below).
3. **Generate** (`GeminiProvider.generate`): the model sees only the verified items and writes the overview, one client question per unclear/missing item, wording for the to-clarify checklist rows, and up to 5 **suggested features**. Suggestions are returned in their own `suggested_features` list with `status: "unconfirmed"`, are dropped if they repeat a confirmed item or contain invented numbers, and never enter `confirmed`.
4. **Compose** (`analyzer.compose`, no AI): AI wording is accepted only if it points at real item ids and adds no numbers that are absent from the request. Confirmed items and confirmed checklist rows always use the verified statement, so stage 3 cannot add requirements.

If stage 3 fails, the response still returns with deterministic questions and wording, and `meta.generation` is `"fallback"` instead of `"ai"`. If stage 1 fails (after one retry), the API returns an error, because there is nothing trustworthy to show.

Setup: put `GEMINI_API_KEY` in `.env` (from Google AI Studio), keep `AI_PROVIDER=gemini`, then run the live check:
```bash
python -m scripts.smoke_test                  # sample request
python -m scripts.smoke_test "Need a blog..." # your own text
```
It prints the full result and confirms every Confirmed quote appears verbatim in your text. `GEMINI_MODEL` defaults to `gemini-flash-latest`; if Google says a model name does not exist, the names in `GEMINI_MODEL_FALLBACKS` are tried automatically (`python -m scripts.list_models` shows what your key can use).

## How evidence verification works
1. The model must return JSON matching `LLMOutput` (schema-validated; retried once on failure).
2. `verifier.find_evidence` searches the original text for each quote: case-sensitive, whole words, only whitespace and wrapping quote marks are forgiven. Paraphrases and "..." quotes fail.
3. Items whose quote fails move to `needs_review`, never to `confirmed`. Verified quotes are replaced with the exact span from the request.
4. A deterministic scan adds seed vague terms (modern, simple, ASAP, clean, ...) the model missed, so those are verified by construction.
5. Missing items are dropped when a Confirmed item already covers them (e.g. a confirmed date removes "deadline").

## Security notes
- API key is read from the environment only; `.env` is git-ignored. CORS is limited to `ALLOWED_ORIGINS`.
- Request text is wrapped in `<client_request>` tags as data, closing tags inside it are stripped, and output is schema-validated.
- Logs contain request IDs, sizes and timings, never request content. Validation errors never echo the submitted input.
- The rate limiter is in-memory per process; use a gateway or Redis for multi-worker deployments.

## Frontend wiring (done: see ../README.md)
Call `POST /api/analyze` and map `data.confirmed/unclear/missing/questions/checklist/brief` into the existing dashboard state. Set `ALLOWED_ORIGINS` to the frontend origin.
`meta.generation` tells the UI whether questions and brief wording came from the AI (`ai`) or the fallback (`fallback`).
The tests stub the Gemini SDK client, so they cover parsing, retries, error mapping and the anti-invention guards without network access. Run `scripts.smoke_test` once with your real key to confirm the live call.
