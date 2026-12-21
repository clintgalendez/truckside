import shutil
import threading
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import Engine, create_engine, func, select, text, update
from sqlalchemy.orm import Session
from structlog.testing import capture_logs

from truckside.ai import JobContext, PermanentAIError, PhotoFinding, TransientAIError
from truckside.config import Settings
from truckside.db import make_session_factory
from truckside.demo import SAMPLE_MEDIA, DemoProvider
from truckside.models import Closeout, CloseoutStatus, Photo, WorkOrder
from truckside.worker import (
    MAX_ATTEMPTS,
    claim,
    finish,
    process_one,
    retry_delay,
    run,
)

QUEUED, PROCESSING = CloseoutStatus.QUEUED, CloseoutStatus.PROCESSING


def add_closeout(
    session: Session, settings: Settings, work_order: WorkOrder, sample: str = "wo-20417"
) -> Closeout:
    photos = sorted(SAMPLE_MEDIA.glob(f"{sample}-*.jpg"))
    for path in [SAMPLE_MEDIA / f"{sample}-voice-note.m4a", *photos]:
        shutil.copy(path, settings.media_dir / path.name)
    closeout = Closeout(
        work_order_id=work_order.id,
        audio_file=f"{sample}-voice-note.m4a",
        photos=[Photo(position=i, file=path.name) for i, path in enumerate(photos)],
    )
    session.add(closeout)
    session.commit()
    return closeout


def another_work_order(session: Session, work_order: WorkOrder, external_id: str) -> WorkOrder:
    other = WorkOrder(
        external_id=external_id,
        status="scheduled",
        customer_name="Sam Whitlow",
        site_address="2 Quarry Road, Millbrook",
        trade="plumbing",
        summary="No hot water.",
        technician_name="Dana Okafor",
        scheduled_start=work_order.scheduled_start,
        fsm_updated_at=work_order.fsm_updated_at,
    )
    session.add(other)
    session.commit()
    return other


def reload(session: Session, closeout: Closeout) -> Closeout:
    session.expire_all()
    return session.get_one(Closeout, closeout.id)


def test_retry_delay_grows_and_is_capped() -> None:
    assert [retry_delay(n).total_seconds() for n in range(1, 5)] == [30, 60, 120, 240]
    assert retry_delay(20) == timedelta(hours=1)


def test_demo_closeout_is_processed_into_a_draft_for_review(
    session: Session, settings: Settings, work_order: WorkOrder
) -> None:
    closeout = add_closeout(session, settings, work_order)

    assert process_one(session, DemoProvider(), settings.media_dir) is True

    stored = reload(session, closeout)
    assert stored.status == CloseoutStatus.NEEDS_REVIEW
    assert stored.transcript is not None
    assert stored.transcript.startswith("Closing out 2417.")
    assert stored.draft is not None
    assert stored.draft["equipment"]["serial_number"] == "2219K0447"
    assert stored.warnings == []
    assert [p.finding["kind"] for p in stored.photos if p.finding] == [
        "nameplate",
        "completed_work",
    ]
    assert stored.attempts == 1
    assert stored.claim_token is None
    assert stored.lease_expires_at is None


def test_nothing_due_returns_false(session: Session, settings: Settings) -> None:
    assert process_one(session, DemoProvider(), settings.media_dir) is False


def test_two_workers_never_claim_the_same_closeout(
    engine: Engine, session: Session, settings: Settings, work_order: WorkOrder
) -> None:
    first = add_closeout(session, settings, work_order)
    second = add_closeout(session, settings, another_work_order(session, work_order, "WO-2"))

    # Three workers claim at the same moment, each inside its own open transaction.
    with Session(engine) as a, Session(engine) as b, Session(engine) as c:
        claim_a = claim(a, QUEUED, PROCESSING)
        claim_b = claim(b, QUEUED, PROCESSING)
        claim_c = claim(c, QUEUED, PROCESSING)
        a.commit()
        b.commit()
        c.commit()

    assert claim_a is not None
    assert claim_b is not None
    assert {claim_a.closeout_id, claim_b.closeout_id} == {first.id, second.id}
    assert claim_c is None


def test_a_claimed_closeout_is_not_claimed_again_while_its_lease_holds(
    session: Session, settings: Settings, work_order: WorkOrder
) -> None:
    add_closeout(session, settings, work_order)
    assert claim(session, QUEUED, PROCESSING) is not None
    session.commit()
    assert claim(session, QUEUED, PROCESSING) is None


def test_expired_lease_is_reclaimed_and_the_stale_worker_cannot_write(
    session: Session, settings: Settings, work_order: WorkOrder
) -> None:
    closeout = add_closeout(session, settings, work_order)
    stale = claim(session, QUEUED, PROCESSING)
    session.commit()
    assert stale is not None
    # The first worker hangs; its lease runs out.
    session.execute(update(Closeout).values(lease_expires_at=func.now() - timedelta(seconds=1)))
    session.commit()

    fresh = claim(session, QUEUED, PROCESSING)
    session.commit()
    assert fresh is not None
    assert fresh.closeout_id == closeout.id
    assert fresh.attempts == 2
    assert fresh.token != stale.token

    # The stale worker comes back with an error; nothing changes.
    assert finish(session, stale, PROCESSING, TransientAIError("late"), pending=QUEUED) is None
    session.commit()
    stored = reload(session, closeout)
    assert stored.status == PROCESSING
    assert stored.claim_token == fresh.token
    assert stored.last_error is None


class BrokenProvider(DemoProvider):
    def __init__(self, error: Exception) -> None:
        super().__init__()
        self.error = error

    def transcribe(self, audio: Path, job: JobContext) -> str:
        raise self.error


def test_transient_errors_are_retried_with_backoff_then_fail(
    session: Session, settings: Settings, work_order: WorkOrder
) -> None:
    closeout = add_closeout(session, settings, work_order)
    provider = BrokenProvider(TransientAIError("transcription: RateLimitError"))
    delays = []

    for attempt in range(1, MAX_ATTEMPTS + 1):
        assert process_one(session, provider, settings.media_dir)
        stored = reload(session, closeout)
        assert stored.attempts == attempt
        assert stored.last_error == "transcription: RateLimitError"
        if attempt < MAX_ATTEMPTS:
            assert stored.status == QUEUED
            delay = session.scalar(select(Closeout.next_attempt_at - func.now()))
            assert delay is not None
            delays.append(delay)
            # Not due yet, so nothing is claimed; then make it due for the next attempt.
            assert process_one(session, provider, settings.media_dir) is False
            session.execute(update(Closeout).values(next_attempt_at=func.now()))
            session.commit()

    assert reload(session, closeout).status == CloseoutStatus.FAILED
    assert delays == sorted(delays)
    assert delays[0] > timedelta(seconds=25)


def test_permanent_errors_fail_immediately_with_the_reason(
    session: Session, settings: Settings, work_order: WorkOrder
) -> None:
    closeout = add_closeout(session, settings, work_order)
    provider = BrokenProvider(PermanentAIError("transcription: HTTP 400: unsupported audio"))

    process_one(session, provider, settings.media_dir)

    stored = reload(session, closeout)
    assert stored.status == CloseoutStatus.FAILED
    assert stored.attempts == 1
    assert stored.last_error == "transcription: HTTP 400: unsupported audio"
    assert stored.draft is None


def test_unexpected_errors_are_retried_like_transient_ones(
    session: Session, settings: Settings, work_order: WorkOrder
) -> None:
    closeout = add_closeout(session, settings, work_order)
    (settings.media_dir / closeout.audio_file).unlink()

    process_one(session, DemoProvider(), settings.media_dir)

    stored = reload(session, closeout)
    assert stored.status == QUEUED
    assert stored.last_error is not None
    assert "No such file" in stored.last_error


def test_run_processes_until_stopped(
    engine: Engine, session: Session, settings: Settings, work_order: WorkOrder
) -> None:
    closeout = add_closeout(session, settings, work_order)
    stop = threading.Event()
    worker = threading.Thread(
        target=run, args=(make_session_factory(engine), DemoProvider(), settings.media_dir, stop)
    )
    worker.start()
    for _ in range(100):
        if reload(session, closeout).status == CloseoutStatus.NEEDS_REVIEW:
            break
        threading.Event().wait(0.05)
    stop.set()
    worker.join(timeout=5)

    assert not worker.is_alive()
    assert reload(session, closeout).status == CloseoutStatus.NEEDS_REVIEW


def test_run_survives_an_unreachable_database(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("truckside.worker.DATABASE_RETRY_SECONDS", 0.01)
    unreachable = create_engine(
        "postgresql+psycopg://u:p@127.0.0.1:1/none", connect_args={"connect_timeout": 1}
    )
    stop = threading.Event()
    worker = threading.Thread(
        target=run,
        args=(make_session_factory(unreachable), DemoProvider(), settings.media_dir, stop),
    )
    with capture_logs() as logs:
        worker.start()
        threading.Event().wait(0.3)
        stop.set()
        worker.join(timeout=5)

    assert not worker.is_alive()
    assert any(entry["event"] == "worker_database_unavailable" for entry in logs)


class LeaseWatchingProvider(DemoProvider):
    """Runs ``on_transcribe`` during the first AI call and records every call made."""

    def __init__(self, session: Session, on_transcribe: str) -> None:
        super().__init__()
        self.session = session
        self.on_transcribe = on_transcribe
        self.calls: list[str] = []

    def transcribe(self, audio: Path, job: JobContext) -> str:
        self.calls.append("transcribe")
        engine = self.session.get_bind()
        assert isinstance(engine, Engine)
        with engine.begin() as connection:
            connection.execute(text(self.on_transcribe))
        return super().transcribe(audio, job)

    def analyse_photo(self, photo: Path, job: JobContext) -> PhotoFinding:
        self.calls.append("analyse_photo")
        return super().analyse_photo(photo, job)


def test_the_lease_is_renewed_before_each_ai_call(
    session: Session, settings: Settings, work_order: WorkOrder
) -> None:
    closeout = add_closeout(session, settings, work_order)
    # The first call takes so long that the lease nearly runs out.
    provider = LeaseWatchingProvider(
        session, "UPDATE closeouts SET lease_expires_at = now() + interval '1 second'"
    )
    seen: list[timedelta] = []
    original = provider.analyse_photo

    def analyse_photo(photo: Path, job: JobContext) -> PhotoFinding:
        left = session.scalar(select(Closeout.lease_expires_at - func.now()))
        assert isinstance(left, timedelta)
        seen.append(left)
        session.rollback()
        return original(photo, job)

    provider.analyse_photo = analyse_photo  # type: ignore[method-assign]
    process_one(session, provider, settings.media_dir)

    assert seen
    assert all(left > timedelta(minutes=14) for left in seen)
    assert reload(session, closeout).status == CloseoutStatus.NEEDS_REVIEW


def test_a_worker_that_lost_its_lease_stops_making_ai_calls(
    session: Session, settings: Settings, work_order: WorkOrder
) -> None:
    closeout = add_closeout(session, settings, work_order)
    # While the first call runs, another worker reclaims the closeout.
    provider = LeaseWatchingProvider(session, "UPDATE closeouts SET claim_token = 'someone-else'")

    assert process_one(session, provider, settings.media_dir) is True

    assert provider.calls == ["transcribe"]
    stored = reload(session, closeout)
    assert stored.status == CloseoutStatus.PROCESSING
    assert stored.claim_token == "someone-else"
    assert stored.transcript is None
