from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from truckside.config import Settings
from truckside.demo import DemoProvider
from truckside.models import Closeout, CloseoutStatus, WorkOrder
from truckside.seed import seed
from truckside.worker import process_one


def test_seed_loads_work_orders_and_queues_the_sample_closeouts(
    database: None, session: Session, settings: Settings
) -> None:
    seed(session, settings)

    zone = ZoneInfo(settings.timezone)
    starts = session.scalars(select(WorkOrder.scheduled_start)).all()
    assert len(starts) == 5
    assert datetime.now(zone).date() in {start.astimezone(zone).date() for start in starts}
    closeouts = session.scalars(select(Closeout)).all()
    assert [c.status for c in closeouts] == [CloseoutStatus.QUEUED] * 2
    stored = {p.name for p in settings.media_dir.iterdir()}
    assert {c.audio_file for c in closeouts} <= stored
    assert not any(name.startswith("wo-") for name in stored)  # random names, as uploads get


def test_seed_is_safe_to_repeat(database: None, session: Session, settings: Settings) -> None:
    seed(session, settings)
    seed(session, settings)
    assert session.scalar(select(func.count()).select_from(WorkOrder)) == 5
    assert session.scalar(select(func.count()).select_from(Closeout)) == 2


def test_seeded_closeouts_reach_review_with_the_demo_provider(
    database: None, session: Session, settings: Settings
) -> None:
    seed(session, settings)
    while process_one(session, DemoProvider(), settings.media_dir):
        pass

    rows = session.execute(
        select(WorkOrder.external_id, Closeout.warnings).join(Closeout.work_order)
    ).all()
    warnings = dict(rows)
    assert warnings["WO-20417"] == []
    assert len(warnings["WO-20418"]) == 1
    assert "W23-118824" in warnings["WO-20418"][0]
