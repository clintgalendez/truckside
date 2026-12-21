import json
from datetime import timedelta
from typing import Any

import httpx2
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from tests.conftest import FSM_API_TOKEN
from tests.factories import add_closeout
from truckside.automation import AutomationWebhook
from truckside.config import Settings
from truckside.demo import DemoProvider
from truckside.fsm import FieldServiceClient
from truckside.fsm_sandbox import create_sandbox
from truckside.models import Closeout, CloseoutStatus, WorkOrder
from truckside.signatures import verify
from truckside.worker import MAX_ATTEMPTS, process_one, sync_one

FINAL = {
    "customer_summary": "We replaced the thermocouple.",
    "work_performed": "Replaced thermocouple.",
    "parts_used": [{"name": "Thermocouple", "quantity": 1}],
    "equipment": {"make": None, "model_number": None, "serial_number": "W23-118842"},
    "follow_up": {"needed": True, "reason": "Replace relief valve.", "urgency": "soon"},
}


@pytest.fixture
def approved(session: Session, settings: Settings, work_order: WorkOrder) -> Closeout:
    closeout = add_closeout(session, settings, work_order, sample="wo-20418")
    process_one(session, DemoProvider(), settings.media_dir)
    session.execute(
        update(Closeout).values(
            status=CloseoutStatus.APPROVED,
            final=FINAL,
            approved_by="office",
            approved_at=func.now(),
            attempts=0,
            next_attempt_at=func.now(),
        )
    )
    session.commit()
    return closeout


@pytest.fixture
def sandbox() -> TestClient:
    return TestClient(
        create_sandbox(FSM_API_TOKEN, ["WO-10001"]),
        base_url="http://fsm.test",
        headers={"Authorization": f"Bearer {FSM_API_TOKEN}"},
    )


def failing(status: int) -> FieldServiceClient:
    return FieldServiceClient(
        httpx2.Client(
            base_url="http://fsm.test",
            transport=httpx2.MockTransport(lambda _: httpx2.Response(status, text="nope")),
        )
    )


def reload(session: Session, closeout: Closeout) -> Closeout:
    session.expire_all()
    return session.get_one(Closeout, closeout.id)


def test_approved_closeout_is_synced(
    session: Session, approved: Closeout, sandbox: TestClient
) -> None:
    assert sync_one(session, FieldServiceClient(sandbox)) is True

    stored = reload(session, approved)
    assert stored.status == CloseoutStatus.SYNCED
    assert stored.synced_at is not None
    assert stored.claim_token is None
    state = sandbox.get("/work-orders/WO-10001").json()
    assert state["status"] == "completed"
    assert state["follow_ups"][0]["urgency"] == "soon"
    assert sync_one(session, FieldServiceClient(sandbox)) is False  # nothing left


def test_server_errors_are_retried_with_backoff(session: Session, approved: Closeout) -> None:
    sync_one(session, failing(503))

    stored = reload(session, approved)
    assert stored.status == CloseoutStatus.APPROVED
    assert stored.last_error is not None
    assert "HTTP 503" in stored.last_error
    due_in = session.scalar(select(Closeout.next_attempt_at - func.now()))
    assert due_in is not None
    assert due_in > timedelta(seconds=25)


def test_sync_fails_after_the_attempt_limit(session: Session, approved: Closeout) -> None:
    for _ in range(MAX_ATTEMPTS):
        session.execute(update(Closeout).values(next_attempt_at=func.now()))
        session.commit()
        sync_one(session, failing(500))
    assert reload(session, approved).status == CloseoutStatus.FAILED


def test_rejections_fail_immediately_with_the_reason(session: Session, approved: Closeout) -> None:
    sync_one(session, failing(404))

    stored = reload(session, approved)
    assert stored.status == CloseoutStatus.FAILED
    assert stored.last_error == "POST /work-orders/WO-10001/notes: HTTP 404: nope"


def test_failed_sync_can_be_retried_from_the_office(
    office: TestClient, session: Session, approved: Closeout, sandbox: TestClient
) -> None:
    sync_one(session, failing(404))
    page = office.get(f"/office/closeouts/{approved.id}").text
    assert "Sync failed" in page
    assert "HTTP 404: nope" in page

    office.post(f"/office/closeouts/{approved.id}/retry")
    assert reload(session, approved).status == CloseoutStatus.APPROVED

    # The test session's transaction began before the retry; the claim must still see it as due.
    assert sync_one(session, FieldServiceClient(sandbox)) is True
    assert reload(session, approved).status == CloseoutStatus.SYNCED
    assert (
        "Written to the field service system on"
        in office.get(f"/office/closeouts/{approved.id}").text
    )


WEBHOOK_URL = "https://hooks.example.test/webhook/secret-path-123"
WEBHOOK_SECRET = "test-automation-secret-0123456789abcdef"


class Receiver:
    """Records signed events and answers with the given statuses, then 200."""

    def __init__(self, *statuses: int) -> None:
        self.statuses = list(statuses)
        self.events: list[dict[str, Any]] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        body = request.read()
        verify(WEBHOOK_SECRET, request.headers.get("Truckside-Signature"), body)
        self.events.append(json.loads(body))
        return httpx2.Response(self.statuses.pop(0) if self.statuses else 200)

    def webhook(self) -> AutomationWebhook:
        http = httpx2.Client(transport=httpx2.MockTransport(self))
        return AutomationWebhook(http, WEBHOOK_URL, WEBHOOK_SECRET)


def test_synced_closeouts_send_a_signed_event(
    session: Session, approved: Closeout, sandbox: TestClient
) -> None:
    receiver = Receiver()
    sync_one(session, FieldServiceClient(sandbox), receiver.webhook())

    assert reload(session, approved).status == CloseoutStatus.SYNCED
    [event] = receiver.events
    assert event["id"] == f"evt_closeout_{approved.id}_synced"
    assert event["type"] == "closeout.synced"
    data = event["data"]
    assert data["work_order"] == "WO-10001"
    assert data["approved_by"] == "office"
    assert data["closeout"]["follow_up"] == {
        "needed": True,
        "reason": "Replace relief valve.",
        "urgency": "soon",
    }


def test_no_event_when_the_fsm_write_fails(session: Session, approved: Closeout) -> None:
    receiver = Receiver()
    sync_one(session, failing(503), receiver.webhook())
    assert receiver.events == []


def test_a_failed_event_retries_the_sync_without_duplicating_fsm_writes(
    session: Session, approved: Closeout, sandbox: TestClient
) -> None:
    receiver = Receiver(503)
    fsm = FieldServiceClient(sandbox)
    sync_one(session, fsm, receiver.webhook())
    assert reload(session, approved).status == CloseoutStatus.APPROVED

    session.execute(update(Closeout).values(next_attempt_at=func.now()))
    session.commit()
    sync_one(session, fsm, receiver.webhook())

    assert reload(session, approved).status == CloseoutStatus.SYNCED
    first, second = receiver.events
    assert first == second  # same id, so receivers can drop the repeat
    assert len(sandbox.get("/work-orders/WO-10001").json()["notes"]) == 1


def test_a_rejected_event_fails_without_revealing_the_webhook_url(
    session: Session, approved: Closeout, sandbox: TestClient
) -> None:
    sync_one(session, FieldServiceClient(sandbox), Receiver(404).webhook())

    stored = reload(session, approved)
    assert stored.status == CloseoutStatus.FAILED
    assert stored.last_error is not None
    assert stored.last_error.startswith("Automation webhook: HTTP 404")
    assert "secret-path" not in stored.last_error
