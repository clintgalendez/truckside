"""Work orders arrive from the field service management (FSM) system over a signed webhook."""

from datetime import datetime
from typing import Annotated, Literal

import structlog
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from truckside.config import Settings
from truckside.db import DbSession
from truckside.models import WorkOrder
from truckside.signatures import SignatureError, verify

log = structlog.get_logger(__name__)
router = APIRouter(max_body_size=1024 * 1024)

SIGNATURE_HEADER = "FSM-Signature"
WORK_ORDER_EVENTS = frozenset({"work_order.assigned", "work_order.updated"})

Text200 = Annotated[str, Field(min_length=1, max_length=200)]


class _Payload(BaseModel):
    # Ignore fields we do not use, so additions on the FSM side do not break the webhook.
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)


class Customer(_Payload):
    name: Text200
    address: Annotated[str, Field(min_length=1, max_length=500)]


class Technician(_Payload):
    name: Text200


class FsmWorkOrder(_Payload):
    id: Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9._-]+$")]
    status: Literal["scheduled", "in_progress", "completed", "cancelled"]
    trade: Annotated[str, Field(min_length=1, max_length=64)]
    summary: Annotated[str, Field(min_length=1, max_length=5000)]
    customer: Customer
    technician: Technician
    scheduled_start: AwareDatetime
    updated_at: AwareDatetime


class Event(_Payload):
    id: Annotated[str, Field(min_length=1, max_length=100)]
    type: Annotated[str, Field(min_length=1, max_length=100)]


class WorkOrderData(_Payload):
    work_order: FsmWorkOrder


class WorkOrderEvent(Event):
    data: WorkOrderData


async def _raw_body(request: Request) -> bytes:
    return await request.body()


@router.post("/webhooks/fsm", response_model=None, tags=["webhooks"])
def receive_fsm_event(
    request: Request, session: DbSession, body: Annotated[bytes, Depends(_raw_body)]
) -> JSONResponse:
    settings: Settings = request.app.state.settings
    try:
        verify(
            settings.fsm_webhook_secret.get_secret_value(),
            request.headers.get(SIGNATURE_HEADER),
            body,
        )
    except SignatureError as exc:
        log.warning("fsm_webhook_rejected", reason=str(exc))
        return JSONResponse({"detail": "Invalid signature"}, status_code=401)

    try:
        event = Event.model_validate_json(body)
        if event.type not in WORK_ORDER_EVENTS:
            # Acknowledge, so the FSM does not keep retrying an event we will never handle.
            log.info("fsm_webhook_ignored", event_id=event.id, event_type=event.type)
            return JSONResponse({"status": "ignored"}, status_code=202)
        work_order = WorkOrderEvent.model_validate_json(body).data.work_order
    except ValidationError as exc:
        log.warning("fsm_webhook_invalid", errors=exc.error_count())
        errors = exc.errors(include_url=False, include_input=False, include_context=False)
        return JSONResponse({"detail": errors}, status_code=422)

    applied = upsert_work_order(session, work_order)
    session.commit()
    log.info(
        "fsm_webhook_processed",
        event_id=event.id,
        event_type=event.type,
        work_order=work_order.id,
        applied=applied,
    )
    return JSONResponse({"status": "applied" if applied else "unchanged"})


def upsert_work_order(session: Session, work_order: FsmWorkOrder) -> bool:
    """Insert or update by FSM id. Returns False when the stored copy is as new or newer.

    Webhooks can be retried and delivered out of order, so an event only wins if the FSM's
    ``updated_at`` is later than the one already stored.
    """
    values: dict[str, str | datetime] = {
        "external_id": work_order.id,
        "status": work_order.status,
        "customer_name": work_order.customer.name,
        "site_address": work_order.customer.address,
        "trade": work_order.trade,
        "summary": work_order.summary,
        "technician_name": work_order.technician.name,
        "scheduled_start": work_order.scheduled_start,
        "fsm_updated_at": work_order.updated_at,
    }
    new = insert(WorkOrder).values(values)
    upsert = new.on_conflict_do_update(
        index_elements=[WorkOrder.external_id],
        set_={**{k: new.excluded[k] for k in values}, "updated_at": func.now()},
        where=WorkOrder.fsm_updated_at < new.excluded.fsm_updated_at,
    ).returning(WorkOrder.id)
    return session.execute(upsert).scalar_one_or_none() is not None
