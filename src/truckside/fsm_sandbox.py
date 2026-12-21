"""A small stand-in for a field service management system's REST API.

For local runs, demos and tests only: state lives in memory and is lost on restart. It
implements the contract ``fsm.py`` relies on, including bearer authentication and
``Idempotency-Key`` replay, so retries can be tested end to end.
"""

import hashlib
import hmac
import itertools
import json
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

import uvicorn
from fastapi import FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, SecretStr, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

from truckside.demo import DEMO_DIR


class Note(BaseModel):
    body: str = Field(min_length=1, max_length=10_000)


class SandboxPart(BaseModel):
    name: str
    quantity: int = Field(ge=1)


class Completion(BaseModel):
    summary: str = Field(min_length=1)
    work_performed: str = Field(min_length=1)
    parts: list[SandboxPart]
    equipment: dict[str, str | None]


class FollowUpRequest(BaseModel):
    reason: str = Field(min_length=1)
    urgency: Literal["routine", "soon", "urgent"]


@dataclass
class SandboxWorkOrder:
    status: str = "scheduled"
    notes: list[str] = field(default_factory=list)
    completion: dict[str, Any] | None = None
    follow_ups: list[dict[str, Any]] = field(default_factory=list)


def demo_work_order_ids() -> list[str]:
    data = json.loads((DEMO_DIR / "work_orders.json").read_text())
    return [work_order["id"] for work_order in data["work_orders"]]


def create_sandbox(token: str, work_order_ids: list[str] | None = None) -> FastAPI:
    app = FastAPI(title="FSM sandbox")
    lock = threading.Lock()
    work_orders = {wid: SandboxWorkOrder() for wid in (work_order_ids or demo_work_order_ids())}
    # Idempotency-Key -> (request fingerprint, status code, response body)
    replies: dict[str, tuple[str, int, dict[str, Any]]] = {}
    follow_up_ids = itertools.count(1)

    @app.middleware("http")
    async def require_token(request: Request, call_next):  # type: ignore[no-untyped-def]
        if request.url.path == "/healthz":
            return await call_next(request)
        given = request.headers.get("authorization", "")
        if not hmac.compare_digest(given.encode(), f"Bearer {token}".encode()):
            return JSONResponse({"detail": "Unauthorized"}, status_code=401)
        return await call_next(request)

    def find(work_order_id: str) -> SandboxWorkOrder:
        if work_order_id not in work_orders:
            raise HTTPException(status_code=404, detail="Work order not found")
        return work_orders[work_order_id]

    def idempotent(
        key: str,
        request: Request,
        body: BaseModel,
        response: Response,
        apply: Callable[[], dict[str, Any]],
    ) -> dict[str, Any]:
        fingerprint = hashlib.sha256(
            f"{request.url.path}\n{body.model_dump_json()}".encode()
        ).hexdigest()
        with lock:
            if key in replies:
                stored, status, reply = replies[key]
                if stored != fingerprint:
                    raise HTTPException(422, "Idempotency-Key reused for a different request")
                response.status_code = status
                response.headers["Idempotent-Replayed"] = "true"
                return reply
            reply = apply()
            replies[key] = (fingerprint, 201, reply)
            response.status_code = 201
            return reply

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/work-orders/{work_order_id}")
    def get_work_order(work_order_id: str) -> dict[str, Any]:
        work_order = find(work_order_id)
        return {"id": work_order_id, **work_order.__dict__}

    @app.post("/work-orders/{work_order_id}/notes")
    def add_note(
        work_order_id: str,
        note: Note,
        request: Request,
        response: Response,
        idempotency_key: str = Header(min_length=1, max_length=200),
    ) -> dict[str, Any]:
        work_order = find(work_order_id)

        def apply() -> dict[str, Any]:
            work_order.notes.append(note.body)
            return {"note": len(work_order.notes)}

        return idempotent(idempotency_key, request, note, response, apply)

    @app.post("/work-orders/{work_order_id}/complete")
    def complete(
        work_order_id: str,
        completion: Completion,
        request: Request,
        response: Response,
        idempotency_key: str = Header(min_length=1, max_length=200),
    ) -> dict[str, Any]:
        work_order = find(work_order_id)

        def apply() -> dict[str, Any]:
            work_order.status = "completed"
            work_order.completion = completion.model_dump()
            return {"status": "completed"}

        return idempotent(idempotency_key, request, completion, response, apply)

    @app.post("/work-orders/{work_order_id}/follow-ups")
    def request_follow_up(
        work_order_id: str,
        follow_up: FollowUpRequest,
        request: Request,
        response: Response,
        idempotency_key: str = Header(min_length=1, max_length=200),
    ) -> dict[str, Any]:
        work_order = find(work_order_id)

        def apply() -> dict[str, Any]:
            created = {"id": f"FU-{next(follow_up_ids)}", **follow_up.model_dump()}
            work_order.follow_ups.append(created)
            return created

        return idempotent(idempotency_key, request, follow_up, response, apply)

    return app


class SandboxSettings(BaseSettings):
    """Only the token: the sandbox stands in for another system and needs no Truckside settings.

    Read from the environment or ``.env``, like Truckside's own settings.
    """

    model_config = SettingsConfigDict(env_file=".env", extra="ignore", env_ignore_empty=True)
    fsm_api_token: SecretStr = Field(min_length=16)


def load_token() -> str:
    try:
        return SandboxSettings().fsm_api_token.get_secret_value()
    except ValidationError:
        raise SystemExit(
            "FSM_API_TOKEN must be set (16+ characters) for the FSM sandbox."
        ) from None


def main(host: str, port: int) -> None:
    uvicorn.run(create_sandbox(load_token()), host=host, port=port, log_config=None)
