import json
from typing import Any

import pytest
from fastapi.testclient import TestClient
from httpx2 import Response
from sqlalchemy import select
from sqlalchemy.orm import Session
from structlog.testing import capture_logs

from tests.conftest import FSM_WEBHOOK_SECRET
from truckside.models import WorkOrder
from truckside.signatures import sign


def event(event_type: str = "work_order.assigned", **work_order: Any) -> dict[str, Any]:
    return {
        "id": "evt_0001",
        "type": event_type,
        "created_at": "2026-12-01T08:00:00Z",
        "data": {
            "work_order": {
                "id": "WO-10001",
                "status": "scheduled",
                "trade": "hvac",
                "summary": "Upstairs unit runs but does not cool.",
                "customer": {"name": "Rowan Ashby", "address": "14 Larch Lane, Millbrook"},
                "technician": {"name": "Dana Okafor"},
                "scheduled_start": "2026-12-02T09:00:00-05:00",
                "updated_at": "2026-12-01T07:59:00Z",
                "unknown_new_field": "ignored",
            }
            | work_order
        },
    }


def post(
    client: TestClient, payload: dict[str, Any] | bytes, signature: str | None = None
) -> Response:
    body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    headers = {"Content-Type": "application/json"}
    headers["FSM-Signature"] = signature or sign(FSM_WEBHOOK_SECRET, body)
    return client.post("/webhooks/fsm", content=body, headers=headers)


def work_orders(session: Session) -> list[WorkOrder]:
    return list(session.scalars(select(WorkOrder).order_by(WorkOrder.id)))


def test_assigned_event_creates_the_work_order(client: TestClient, session: Session) -> None:
    response = post(client, event())

    assert response.status_code == 200
    assert response.json() == {"status": "applied"}
    [stored] = work_orders(session)
    assert stored.external_id == "WO-10001"
    assert stored.customer_name == "Rowan Ashby"
    assert stored.site_address == "14 Larch Lane, Millbrook"
    assert stored.technician_name == "Dana Okafor"
    assert stored.scheduled_start.isoformat() == "2026-12-02T14:00:00+00:00"


def test_replaying_an_event_changes_nothing(client: TestClient, session: Session) -> None:
    post(client, event())
    first = work_orders(session)[0]
    updated_at = first.updated_at
    session.expire_all()

    response = post(client, event())

    assert response.json() == {"status": "unchanged"}
    [stored] = work_orders(session)
    assert stored.updated_at == updated_at


def test_newer_update_wins_and_older_one_arriving_late_is_ignored(
    client: TestClient, session: Session
) -> None:
    post(client, event())
    newer = event("work_order.updated", status="in_progress", updated_at="2026-12-02T09:05:00Z")
    older = event("work_order.updated", status="cancelled", updated_at="2026-12-01T12:00:00Z")

    assert post(client, newer).json() == {"status": "applied"}
    assert post(client, older).json() == {"status": "unchanged"}

    [stored] = work_orders(session)
    assert stored.status == "in_progress"


@pytest.mark.parametrize(
    "signature",
    [
        "t=1,v1=" + "0" * 64,  # stale
        "garbage",
        sign("another-secret-of-sufficient-length!!", b"{}"),
    ],
)
def test_bad_signatures_are_rejected_and_nothing_is_written(
    client: TestClient, session: Session, signature: str
) -> None:
    with capture_logs() as logs:
        response = post(client, event(), signature=signature)

    assert response.status_code == 401
    assert work_orders(session) == []
    assert logs[0]["event"] == "fsm_webhook_rejected"


def test_signature_must_cover_the_exact_body(client: TestClient, session: Session) -> None:
    body = json.dumps(event()).encode()
    response = post(client, body + b"\n", signature=sign(FSM_WEBHOOK_SECRET, body))
    assert response.status_code == 401
    assert work_orders(session) == []


def test_missing_signature_is_rejected(client: TestClient, session: Session) -> None:
    response = client.post("/webhooks/fsm", json=event())
    assert response.status_code == 401
    assert work_orders(session) == []


@pytest.mark.parametrize(
    "payload",
    [
        b"not json",
        json.dumps(event(status="on_hold")).encode(),
        json.dumps(event(scheduled_start="2026-12-02T09:00:00")).encode(),  # no time zone
        json.dumps(event(id="WO 1; DROP TABLE")).encode(),
        json.dumps(event(customer={"name": "", "address": "x"})).encode(),
    ],
)
def test_malformed_payloads_are_rejected_without_echoing_input(
    client: TestClient, session: Session, payload: bytes
) -> None:
    response = post(client, payload)

    assert response.status_code == 422
    assert "input" not in json.dumps(response.json())
    assert work_orders(session) == []


def test_unknown_event_types_are_acknowledged_and_ignored(
    client: TestClient, session: Session
) -> None:
    response = post(client, {"id": "evt_9", "type": "invoice.paid", "data": {}})

    assert response.status_code == 202
    assert response.json() == {"status": "ignored"}
    assert work_orders(session) == []


def test_oversized_bodies_are_refused(client: TestClient) -> None:
    body = b"{" + b" " * (1024 * 1024) + b"}"
    assert post(client, body).status_code == 413
