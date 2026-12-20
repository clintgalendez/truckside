"""FastAPI application factory."""

import re
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

from truckside import health, work_orders
from truckside.config import Settings, load_settings
from truckside.db import make_engine, make_session_factory
from truckside.logs import configure_logging

log = structlog.get_logger(__name__)

_REQUEST_ID = re.compile(r"[A-Za-z0-9._-]{1,64}")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()
    configure_logging(settings)
    engine = make_engine(settings.database_url)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        engine.dispose()

    app = FastAPI(title="Truckside", lifespan=lifespan)
    app.state.settings = settings
    app.state.sessions = make_session_factory(engine)
    app.middleware("http")(_log_requests)
    app.include_router(health.router)
    app.include_router(work_orders.router)
    return app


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
