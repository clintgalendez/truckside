"""Liveness and readiness probes for the container runtime."""

import structlog
from fastapi import APIRouter
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from truckside.db import DbSession

log = structlog.get_logger(__name__)
router = APIRouter(tags=["health"])


@router.get("/healthz")
def healthz() -> dict[str, str]:
    """The process is up and serving requests."""
    return {"status": "ok"}


@router.get("/readyz", response_model=None)
def readyz(session: DbSession) -> JSONResponse:
    """The service can do useful work: the database answers."""
    try:
        session.execute(text("SELECT 1"))
    except SQLAlchemyError:
        log.warning("database_unavailable", exc_info=True)
        return JSONResponse({"status": "unavailable"}, status_code=503)
    return JSONResponse({"status": "ok"})
