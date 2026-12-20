"""Database tables."""

from datetime import datetime

from sqlalchemy import DateTime, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from truckside.db import Base


class WorkOrder(Base):
    """A local copy of a job from the field service management (FSM) system."""

    __tablename__ = "work_orders"

    id: Mapped[int] = mapped_column(primary_key=True)
    external_id: Mapped[str] = mapped_column(String(64), unique=True)
    status: Mapped[str] = mapped_column(String(32))
    customer_name: Mapped[str] = mapped_column(String(200))
    site_address: Mapped[str] = mapped_column(String(500))
    trade: Mapped[str] = mapped_column(String(64))
    summary: Mapped[str] = mapped_column(Text)
    technician_name: Mapped[str] = mapped_column(String(200))
    scheduled_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # The FSM's last-modified time; used to ignore webhook events that arrive out of order.
    fsm_updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
