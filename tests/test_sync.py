from datetime import timedelta

import httpx2
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from tests.conftest import FSM_API_TOKEN
from tests.factories import add_closeout
from truckside.config import Settings
from truckside.demo import DemoProvider
from truckside.fsm import FieldServiceClient
from truckside.fsm_sandbox import create_sandbox
from truckside.models import Closeout, CloseoutStatus, WorkOrder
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
