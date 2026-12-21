"""Database rows for tests."""

from sqlalchemy.orm import Session

from truckside.config import Settings
from truckside.models import Closeout, WorkOrder
from truckside.seed import add_sample_closeout


def add_closeout(
    session: Session, settings: Settings, work_order: WorkOrder, sample: str = "wo-20417"
) -> Closeout:
    return add_sample_closeout(session, settings.media_dir, work_order, sample)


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
