import logging
import mimetypes
import re
import time
import uuid
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from .api import router
from .config import Settings, get_settings
from .errors import AppError
from .providers import build_provider
from .rate_limit import SlidingWindowLimiter
from .schemas import ErrorBody, ErrorEnvelope

logger = logging.getLogger("briefready")
_RID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def _error(request: Request, code: str, message: str, status: int,
           details: list[dict] | None = None, headers: dict | None = None) -> JSONResponse:
    body = ErrorEnvelope(error=ErrorBody(code=code, message=message, details=details or [],
                                         request_id=getattr(request.state, "request_id", None)))
    return JSONResponse(body.model_dump(), status_code=status, headers=headers)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s %(message)s")

    app = FastAPI(title="BriefReady API", version="0.1.0",
                  description="Turns informal project requests into verified draft briefs.")
    app.state.settings = settings
    app.state.provider = build_provider(settings)
    app.state.limiter = SlidingWindowLimiter(settings.rate_limit_requests, settings.rate_limit_window_seconds)
    app.state.verify_limiter = SlidingWindowLimiter(settings.verify_rate_limit_requests, settings.rate_limit_window_seconds)
    if app.state.provider is None:
        logger.warning("AI provider not configured; /api/analyze will return 503")

    app.add_middleware(CORSMiddleware, allow_origins=settings.origins, allow_methods=["GET", "POST", "OPTIONS"],
                       allow_headers=["Content-Type", "X-Request-ID"], expose_headers=["X-Request-ID", "Retry-After"])

    @app.middleware("http")
    async def request_context(request: Request, call_next):
        rid = request.headers.get("x-request-id", "")
        request.state.request_id = rid if _RID.match(rid) else uuid.uuid4().hex[:12]
        length = request.headers.get("content-length")
        if length and length.isdigit() and int(length) > settings.max_input_chars * 4 + 2048:
            resp = _error(request, "PAYLOAD_TOO_LARGE", "Request body is too large.", 413)
        else:
            start = time.perf_counter()
            resp = await call_next(request)
            logger.info("%s %s -> %s (%dms) request_id=%s", request.method, request.url.path,
                        resp.status_code, (time.perf_counter() - start) * 1000, request.state.request_id)
        resp.headers["X-Request-ID"] = request.state.request_id
        return resp

    @app.exception_handler(AppError)
    async def app_error(request: Request, exc: AppError):
        return _error(request, exc.code, exc.message, exc.status_code, exc.details, exc.headers)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        # Build details by hand so the submitted text is never echoed back.
        details = [{"field": ".".join(str(p) for p in e["loc"][1:]) or "body",
                    "message": str(e["msg"]).removeprefix("Value error, ")} for e in exc.errors()]
        return _error(request, "VALIDATION_ERROR", "The request body is invalid.", 422, details)

    @app.exception_handler(Exception)
    async def unexpected(request: Request, exc: Exception):
        logger.error("Unhandled %s request_id=%s", type(exc).__name__, getattr(request.state, "request_id", None))
        return _error(request, "INTERNAL_ERROR", "Something went wrong on our side.", 500)

    app.include_router(router)

    # Serve the website itself from the same server: one URL, no CORS problems.
    mimetypes.add_type("text/javascript", ".js")  # some Windows setups map .js to text/plain
    front = Path(settings.frontend_dir) if settings.frontend_dir else Path(__file__).resolve().parents[1] / "frontend"
    if (front / "index.html").exists():
        app.mount("/", StaticFiles(directory=front, html=True), name="frontend")
    else:
        logger.warning("Frontend folder not found at %s; only the API is available", front)
    return app


app = create_app()
