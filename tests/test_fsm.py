from collections.abc import Callable
from pathlib import Path

import httpx2
import pytest
from fastapi.testclient import TestClient

from tests.conftest import FSM_API_TOKEN
from truckside.ai import Equipment, FollowUp, Part
from truckside.fsm import FieldServiceClient
from truckside.fsm_sandbox import create_sandbox, load_token
from truckside.outbound import PermanentSyncError, TransientSyncError
from truckside.review import FinalCloseout

FINAL = FinalCloseout(
    customer_summary="We replaced a failed capacitor.",
    work_performed="Replaced 45/5 uF dual run capacitor.",
    parts_used=[Part(name="Dual run capacitor 45/5 uF", quantity=1)],
    equipment=Equipment(make="Aldermoor Climate", model_number="AHP-4024S", serial_number=None),
    follow_up=FollowUp(needed=True, reason="Clean the outdoor coil.", urgency="routine"),
)


@pytest.fixture
def sandbox() -> TestClient:
    return TestClient(
        create_sandbox(FSM_API_TOKEN, ["WO-1", "WO-2"]),
        base_url="http://fsm.test",
        headers={"Authorization": f"Bearer {FSM_API_TOKEN}"},
    )


def mocked(handler: Callable[[httpx2.Request], httpx2.Response]) -> FieldServiceClient:
    return FieldServiceClient(
        httpx2.Client(base_url="http://fsm.test", transport=httpx2.MockTransport(handler))
    )


def test_sync_writes_a_note_the_completion_and_a_follow_up(sandbox: TestClient) -> None:
    FieldServiceClient(sandbox).sync_closeout(7, "WO-1", FINAL)

    state = sandbox.get("/work-orders/WO-1").json()
    assert state["status"] == "completed"
    assert state["notes"] == [
        "Closeout approved in Truckside.\n\nReplaced 45/5 uF dual run capacitor."
    ]
    assert state["completion"]["parts"] == [{"name": "Dual run capacitor 45/5 uF", "quantity": 1}]
    assert state["completion"]["equipment"]["model_number"] == "AHP-4024S"
    assert state["follow_ups"] == [
        {"id": "FU-1", "reason": "Clean the outdoor coil.", "urgency": "routine"}
    ]


def test_a_retried_sync_creates_exactly_one_note_and_follow_up(sandbox: TestClient) -> None:
    client = FieldServiceClient(sandbox)
    client.sync_closeout(7, "WO-1", FINAL)
    client.sync_closeout(7, "WO-1", FINAL)

    state = sandbox.get("/work-orders/WO-1").json()
    assert len(state["notes"]) == 1
    assert len(state["follow_ups"]) == 1


def test_different_closeouts_are_not_deduplicated(sandbox: TestClient) -> None:
    client = FieldServiceClient(sandbox)
    client.sync_closeout(7, "WO-1", FINAL)
    client.sync_closeout(8, "WO-2", FINAL)
    assert sandbox.get("/work-orders/WO-2").json()["follow_ups"][0]["id"] == "FU-2"


def test_no_follow_up_request_when_none_is_needed(sandbox: TestClient) -> None:
    final = FINAL.model_copy(
        update={"follow_up": FollowUp(needed=False, reason=None, urgency="none")}
    )
    FieldServiceClient(sandbox).sync_closeout(7, "WO-1", final)
    assert sandbox.get("/work-orders/WO-1").json()["follow_ups"] == []


def test_requests_carry_stable_idempotency_keys() -> None:
    keys: list[str] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        keys.append(request.headers["Idempotency-Key"])
        return httpx2.Response(201, json={})

    mocked(handler).sync_closeout(7, "WO-1", FINAL)
    assert keys == [
        "truckside-closeout-7-note",
        "truckside-closeout-7-complete",
        "truckside-closeout-7-follow-up",
    ]


@pytest.mark.parametrize("status", [500, 502, 503, 408, 409, 429])
def test_server_errors_and_throttling_are_transient(status: int) -> None:
    with pytest.raises(TransientSyncError, match=f"HTTP {status}"):
        mocked(lambda _: httpx2.Response(status, text="busy")).sync_closeout(7, "WO-1", FINAL)


def test_network_errors_are_transient() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectTimeout("timed out", request=request)

    with pytest.raises(TransientSyncError, match="ConnectTimeout"):
        mocked(handler).sync_closeout(7, "WO-1", FINAL)


def test_unknown_work_order_is_a_permanent_error_with_a_readable_reason(
    sandbox: TestClient,
) -> None:
    with pytest.raises(PermanentSyncError) as error:
        FieldServiceClient(sandbox).sync_closeout(7, "WO-404", FINAL)
    assert str(error.value).startswith("POST /work-orders/WO-404/notes: HTTP 404:")
    assert "Work order not found" in str(error.value)


def test_wrong_token_is_a_permanent_error(sandbox: TestClient) -> None:
    sandbox.headers["Authorization"] = "Bearer wrong"
    with pytest.raises(PermanentSyncError, match="HTTP 401"):
        FieldServiceClient(sandbox).sync_closeout(7, "WO-1", FINAL)


def test_sandbox_rejects_a_reused_key_with_a_different_body(sandbox: TestClient) -> None:
    headers = {"Idempotency-Key": "k1"}
    assert sandbox.post("/work-orders/WO-1/notes", json={"body": "a"}, headers=headers).is_success
    replay = sandbox.post("/work-orders/WO-1/notes", json={"body": "a"}, headers=headers)
    assert replay.headers["Idempotent-Replayed"] == "true"
    changed = sandbox.post("/work-orders/WO-1/notes", json={"body": "b"}, headers=headers)
    assert changed.status_code == 422


def test_sandbox_requires_an_idempotency_key_and_a_token(sandbox: TestClient) -> None:
    assert sandbox.post("/work-orders/WO-1/notes", json={"body": "a"}).status_code == 422
    del sandbox.headers["Authorization"]
    assert sandbox.get("/work-orders/WO-1").status_code == 401
    assert sandbox.get("/healthz").status_code == 200


def test_sandbox_reads_its_token_from_the_environment_or_dotenv(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("FSM_API_TOKEN", raising=False)
    with pytest.raises(SystemExit, match="FSM_API_TOKEN must be set"):
        load_token()

    (tmp_path / ".env").write_text("FSM_API_TOKEN=token-from-dotenv-0123\n")
    assert load_token() == "token-from-dotenv-0123"

    monkeypatch.setenv("FSM_API_TOKEN", "token-from-environment")
    assert load_token() == "token-from-environment"
