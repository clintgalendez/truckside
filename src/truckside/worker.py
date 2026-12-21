"""Background worker: a PostgreSQL-backed queue for slow, failure-prone work.

A closeout is claimed with ``FOR UPDATE SKIP LOCKED`` so concurrent workers never take the same
one, and the claim carries a lease and a random token. If a worker dies, the lease expires and
another worker reclaims the closeout. Results are written only while the token still matches,
so a slow worker whose lease expired cannot overwrite newer results (ADR 8).
"""

import secrets
import signal
import threading
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from types import FrameType

import httpx2
import structlog
from sqlalchemy import ColumnElement, func, select, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, selectinload, sessionmaker

from truckside.ai import AIProvider, JobContext, PermanentAIError, TransientAIError, make_provider
from truckside.automation import AutomationWebhook, closeout_synced
from truckside.config import Settings
from truckside.db import make_engine, make_session_factory
from truckside.drafting import process
from truckside.fsm import FieldServiceClient, make_fsm_client
from truckside.models import Closeout, CloseoutStatus, Photo
from truckside.outbound import PermanentSyncError, TransientSyncError
from truckside.review import FinalCloseout

log = structlog.get_logger(__name__)

LEASE = timedelta(minutes=15)  # longer than the slowest expected run (8 AI calls with retries)
MAX_ATTEMPTS = 5
BASE_DELAY = timedelta(seconds=30)
MAX_DELAY = timedelta(hours=1)
POLL_SECONDS = 2.0
DATABASE_RETRY_SECONDS = 10.0


@dataclass(frozen=True)
class Claim:
    closeout_id: int
    token: str
    attempts: int


def retry_delay(attempts: int) -> timedelta:
    """Exponential backoff: 30 s, 1 min, 2 min, 4 min, … capped at one hour."""
    return min(BASE_DELAY * 2 ** (attempts - 1), MAX_DELAY)


def claim(session: Session, pending: CloseoutStatus, working: CloseoutStatus) -> Claim | None:
    """Claim the next due closeout in ``pending``, or one in ``working`` whose lease expired.

    The caller commits, which makes the claim visible to other workers.
    """
    # statement_timestamp(), not now(): now() is when the caller's transaction began, which
    # can be well before this statement and would hide closeouts that have since become due.
    current = func.statement_timestamp()
    due = (
        select(Closeout.id)
        .where(
            ((Closeout.status == pending) & (Closeout.next_attempt_at <= current))
            | ((Closeout.status == working) & (Closeout.lease_expires_at < current))
        )
        .order_by(Closeout.next_attempt_at, Closeout.id)
        .limit(1)
        .with_for_update(skip_locked=True)
        .scalar_subquery()
    )
    token = secrets.token_hex(16)
    row = session.execute(
        update(Closeout)
        .where(Closeout.id == due)
        .values(
            status=working,
            claim_token=token,
            lease_expires_at=current + LEASE,
            attempts=Closeout.attempts + 1,
            updated_at=func.now(),
        )
        .returning(Closeout.id, Closeout.attempts)
    ).one_or_none()
    return None if row is None else Claim(row.id, token, row.attempts)


def _holding(claimed: Claim, working: CloseoutStatus) -> ColumnElement[bool]:
    """WHERE clause: the closeout is still ours."""
    return (
        (Closeout.id == claimed.closeout_id)
        & (Closeout.claim_token == claimed.token)
        & (Closeout.status == working)
    )


def finish(
    session: Session,
    claimed: Claim,
    working: CloseoutStatus,
    error: Exception,
    *,
    pending: CloseoutStatus,
) -> CloseoutStatus | None:
    """Record a failure: back to ``pending`` with backoff if transient, else ``failed``.

    Returns the new status, or None if the claim was lost.
    """
    permanent = isinstance(error, PermanentAIError | PermanentSyncError)
    retry = not permanent and claimed.attempts < MAX_ATTEMPTS
    status = pending if retry else CloseoutStatus.FAILED
    updated = session.execute(
        update(Closeout)
        .where(_holding(claimed, working))
        .values(
            status=status,
            next_attempt_at=func.now() + retry_delay(claimed.attempts),
            last_error=str(error)[:500] or type(error).__name__,
            claim_token=None,
            lease_expires_at=None,
            updated_at=func.now(),
        )
        .returning(Closeout.id)
    ).one_or_none()
    return status if updated else None


class LeaseLost(Exception):
    """Another worker has taken over this closeout."""


def renew(session: Session, claimed: Claim, working: CloseoutStatus) -> None:
    """Extend the lease, or raise ``LeaseLost`` so no more paid AI calls are made for it."""
    renewed = session.execute(
        update(Closeout)
        .where(_holding(claimed, working))
        .values(lease_expires_at=func.now() + LEASE)
        .returning(Closeout.id)
    ).one_or_none()
    session.commit()
    if renewed is None:
        raise LeaseLost


def process_one(session: Session, provider: AIProvider, media_dir: Path) -> bool:
    """Claim and process one queued closeout. Returns False when nothing was due."""
    working = CloseoutStatus.PROCESSING
    claimed = claim(session, CloseoutStatus.QUEUED, working)
    session.commit()
    if claimed is None:
        return False
    log_ = log.bind(closeout=claimed.closeout_id, attempt=claimed.attempts)

    closeout = session.scalars(
        select(Closeout)
        .where(Closeout.id == claimed.closeout_id)
        .options(selectinload(Closeout.photos), selectinload(Closeout.work_order))
    ).one()
    job = JobContext(
        work_order=closeout.work_order.external_id,
        trade=closeout.work_order.trade,
        summary=closeout.work_order.summary,
    )
    photos = list(closeout.photos)
    session.rollback()  # release the snapshot; AI calls can take minutes

    try:
        result = process(
            provider,
            job,
            media_dir / closeout.audio_file,
            [media_dir / p.file for p in photos],
            # Each AI call is bounded by the client timeout and retries, well under the lease;
            # renewing before each one keeps long closeouts (many photos) owned by this worker.
            before_step=lambda: renew(session, claimed, working),
        )
    except LeaseLost:
        log_.warning("processing_abandoned", reason="claim lost; another worker owns it")
        return True
    except (TransientAIError, PermanentAIError) as exc:
        status = finish(session, claimed, working, exc, pending=CloseoutStatus.QUEUED)
        session.commit()
        log_.warning("processing_failed", error=str(exc), status=status)
        return True
    except Exception as exc:
        # Unexpected (a missing file, a bug): retry within the attempt limit, then fail.
        status = finish(session, claimed, working, exc, pending=CloseoutStatus.QUEUED)
        session.commit()
        log_.exception("processing_crashed", status=status)
        return True

    saved = session.execute(
        update(Closeout)
        .where(_holding(claimed, working))
        .values(
            status=CloseoutStatus.NEEDS_REVIEW,
            transcript=result.transcript,
            draft=result.draft.model_dump(mode="json"),
            warnings=result.warnings,
            last_error=None,
            claim_token=None,
            lease_expires_at=None,
            updated_at=func.now(),
        )
        .returning(Closeout.id)
    ).one_or_none()
    if saved:
        for photo, finding in zip(photos, result.findings, strict=True):
            session.execute(
                update(Photo).where(Photo.id == photo.id).values(finding=finding.model_dump())
            )
    session.commit()
    if saved:
        log_.info("processing_done", warnings=len(result.warnings))
    else:
        log_.warning("processing_discarded", reason="claim lost; another worker owns it")
    return True


def sync_one(
    session: Session, fsm: FieldServiceClient, webhook: AutomationWebhook | None = None
) -> bool:
    """Claim and sync one approved closeout. Returns False when nothing was due.

    Syncing writes to the FSM, then sends the ``closeout.synced`` event if a webhook is set.
    A failure in either retries both; the FSM writes replay as no-ops (ADR 10, ADR 11).
    """
    working = CloseoutStatus.SYNCING
    claimed = claim(session, CloseoutStatus.APPROVED, working)
    session.commit()
    if claimed is None:
        return False
    log_ = log.bind(closeout=claimed.closeout_id, attempt=claimed.attempts)
    closeout = session.scalars(
        select(Closeout)
        .where(Closeout.id == claimed.closeout_id)
        .options(selectinload(Closeout.work_order))
    ).one()
    work_order = closeout.work_order.external_id
    final = FinalCloseout.model_validate(closeout.final)
    event = closeout_synced(closeout, final)
    session.rollback()

    try:
        fsm.sync_closeout(claimed.closeout_id, work_order, final)
        if webhook:
            webhook.send(event)
    except (TransientSyncError, PermanentSyncError) as exc:
        status = finish(session, claimed, working, exc, pending=CloseoutStatus.APPROVED)
        session.commit()
        log_.warning("sync_failed", error=str(exc), status=status)
        return True
    except Exception as exc:
        status = finish(session, claimed, working, exc, pending=CloseoutStatus.APPROVED)
        session.commit()
        log_.exception("sync_crashed", status=status)
        return True

    synced = session.execute(
        update(Closeout)
        .where(_holding(claimed, working))
        .values(
            status=CloseoutStatus.SYNCED,
            synced_at=func.now(),
            last_error=None,
            claim_token=None,
            lease_expires_at=None,
            updated_at=func.now(),
        )
        .returning(Closeout.id)
    ).one_or_none()
    session.commit()
    if synced:
        log_.info("sync_done", work_order=work_order)
    else:
        # Safe: every FSM write used an idempotency key, so the new owner's writes are no-ops.
        log_.warning("sync_discarded", reason="claim lost; another worker owns it")
    return True


def run(
    sessions: sessionmaker[Session],
    provider: AIProvider,
    fsm: FieldServiceClient,
    media_dir: Path,
    stop: threading.Event,
    webhook: AutomationWebhook | None = None,
) -> None:
    """Process and sync until ``stop`` is set, sleeping briefly when there is nothing to do."""
    log.info("worker_started")
    while not stop.is_set():
        try:
            with sessions() as session:
                processed = process_one(session, provider, media_dir)
                synced = sync_one(session, fsm, webhook)
                worked = processed or synced
        except OperationalError:
            # The database is unreachable (restart, failover). Leases cover in-flight work.
            log.exception("worker_database_unavailable")
            worked = False
            stop.wait(DATABASE_RETRY_SECONDS)
        if not worked:
            stop.wait(POLL_SECONDS)
    log.info("worker_stopped")


def main(settings: Settings) -> None:
    stop = threading.Event()

    def request_stop(signum: int, _: FrameType | None) -> None:
        log.info("worker_stopping", signal=signal.Signals(signum).name)
        stop.set()  # finish the current closeout, then exit

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    engine = make_engine(settings.database_url)
    fsm = make_fsm_client(
        str(settings.fsm_base_url),
        settings.fsm_api_token.get_secret_value(),
        settings.fsm_timeout_seconds,
    )
    webhook = None
    if settings.automation_webhook_url and settings.automation_webhook_secret:
        webhook = AutomationWebhook(
            httpx2.Client(timeout=settings.fsm_timeout_seconds),
            str(settings.automation_webhook_url),
            settings.automation_webhook_secret.get_secret_value(),
        )
    sessions = make_session_factory(engine)
    try:
        run(sessions, make_provider(settings), fsm, settings.media_dir, stop, webhook)
    finally:
        engine.dispose()
