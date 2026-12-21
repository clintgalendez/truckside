"""Synthetic data for local runs: the demo work orders, and closeouts for the two sample jobs.

Safe to run repeatedly. Work orders are rescheduled relative to today; a sample closeout is only
added when its work order has none, and it is queued so the worker processes it as usual.
"""

import json
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import structlog
from sqlalchemy import select
from sqlalchemy.orm import Session

from truckside.config import Settings
from truckside.demo import DEMO_DIR, SAMPLE_MEDIA
from truckside.models import Closeout, Photo, WorkOrder
from truckside.uploads import store
from truckside.work_orders import FsmWorkOrder, upsert_work_order

log = structlog.get_logger(__name__)

SAMPLE_JOBS = ("WO-20417", "WO-20418")


def add_sample_closeout(
    session: Session, media_dir: Path, work_order: WorkOrder, sample: str
) -> Closeout:
    """Queue a closeout made from the bundled sample media, stored under random names."""
    photos = sorted(SAMPLE_MEDIA.glob(f"{sample}-*.jpg"))
    closeout = Closeout(
        work_order_id=work_order.id,
        audio_file=store(
            media_dir, (SAMPLE_MEDIA / f"{sample}-voice-note.m4a").read_bytes(), ".m4a"
        ),
        photos=[
            Photo(position=i, file=store(media_dir, path.read_bytes(), ".jpg"))
            for i, path in enumerate(photos)
        ],
    )
    session.add(closeout)
    session.commit()
    return closeout


def seed(session: Session, settings: Settings) -> None:
    settings.media_dir.mkdir(parents=True, exist_ok=True)
    zone = ZoneInfo(settings.timezone)
    today = datetime.now(zone).date()
    now = datetime.now(UTC)
    for item in json.loads((DEMO_DIR / "work_orders.json").read_text())["work_orders"]:
        start = datetime.combine(
            today + timedelta(days=item["day"]), time.fromisoformat(item["time"]), zone
        )
        upsert_work_order(
            session,
            FsmWorkOrder.model_validate(
                {**item, "status": "scheduled", "scheduled_start": start, "updated_at": now}
            ),
        )
    session.commit()

    for external_id in SAMPLE_JOBS:
        work_order = session.scalars(
            select(WorkOrder).where(WorkOrder.external_id == external_id)
        ).one()
        has_closeout = session.scalar(
            select(Closeout.id).where(Closeout.work_order_id == work_order.id)
        )
        if has_closeout is None:
            add_sample_closeout(session, settings.media_dir, work_order, external_id.lower())
            log.info("seed_closeout_queued", work_order=external_id)
    log.info("seed_done")
