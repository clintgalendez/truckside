"""FastAPI application factory."""

import re
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, Request, Response
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException
from starlette.middleware.sessions import SessionMiddleware

from truckside import auth, capture, health, office, work_orders
from truckside.config import Settings, load_settings
from truckside.db import make_engine, make_session_factory
from truckside.logs import configure_logging
from truckside.web import PACKAGE_DIR, make_templates, render

log = structlog.get_logger(__name__)

_REQUEST_ID = re.compile(r"[A-Za-z0-9._-]{1,64}")

SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' blob: data:; media-src 'self' blob:; "
        "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
    ),
    # Capture links carry a token in the path; never send it to other sites. Not "no-referrer":
    # under that policy browsers send "Origin: null" on form posts, defeating the origin check.
    "Referrer-Policy": "same-origin",
    "X-Content-Type-Options": "nosniff",
    "Permissions-Policy": "microphone=(self), camera=(self), geolocation=()",
}


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()
    configure_logging(settings)
    engine = make_engine(settings.database_url)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        engine.dispose()

    settings.media_dir.mkdir(parents=True, exist_ok=True)
    app = FastAPI(title="Truckside", lifespan=lifespan)
    app.state.settings = settings
    app.state.sessions = make_session_factory(engine)
    app.state.templates = make_templates(settings)
    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.session_secret.get_secret_value(),
        session_cookie="truckside_session",
        max_age=8 * 60 * 60,  # one working day
        same_site="lax",
        https_only=settings.secure_cookies,
    )
    app.middleware("http")(_security_headers)
    app.middleware("http")(_log_requests)
    app.exception_handler(HTTPException)(_http_error)
    app.exception_handler(auth.SignInRequired)(auth.sign_in_redirect)
    app.mount("/static", StaticFiles(directory=PACKAGE_DIR / "static"), name="static")
    app.include_router(health.router)
    app.include_router(work_orders.router)
    app.include_router(capture.router)
    app.include_router(auth.router)
    app.include_router(office.router)
    return app


async def _http_error(request: Request, exc: HTTPException) -> Response:
    """Browsers get an HTML error page; API clients keep FastAPI's JSON errors."""
    if exc.status_code == 404 and "text/html" in request.headers.get("accept", ""):
        return render(request, "not_found.html", {}, status_code=404)
    return await http_exception_handler(request, exc)


async def _security_headers(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    response = await call_next(request)
    for name, value in SECURITY_HEADERS.items():
        response.headers.setdefault(name, value)
    if not request.url.path.startswith("/static/"):
        # Pages show customer details; keep them out of shared and browser caches.
        response.headers.setdefault("Cache-Control", "no-store")
    return response


async def _log_requests(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """One log line per request, with a request id that every log line in between carries."""
    incoming = request.headers.get("x-request-id", "")
    request_id = incoming if _REQUEST_ID.fullmatch(incoming) else uuid.uuid4().hex
    structlog.contextvars.bind_contextvars(request_id=request_id)
    started = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception:
        log.exception("unhandled_error", method=request.method, route=_route(request))
        response = JSONResponse({"detail": "Internal server error"}, status_code=500)
    log.info(
        "request",
        method=request.method,
        # The route template, not the path: capture links carry an access token in the path.
        route=_route(request),
        status=response.status_code,
        duration_ms=round((time.perf_counter() - started) * 1000, 1),
    )
    response.headers["X-Request-ID"] = request_id
    structlog.contextvars.unbind_contextvars("request_id")
    return response


def _route(request: Request) -> str:
    route = request.scope.get("route")
    return getattr(route, "path", "unmatched")
