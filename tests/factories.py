"""Database rows for tests."""

import shutil

from sqlalchemy.orm import Session

from truckside.config import Settings
from truckside.demo import SAMPLE_MEDIA
from truckside.models import Closeout, Photo, WorkOrder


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
