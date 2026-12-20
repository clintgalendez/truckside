"""Database tables."""

from datetime import datetime
from enum import StrEnum

from sqlalchemy import DateTime, Enum, ForeignKey, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from truckside.db import Base


class CloseoutStatus(StrEnum):
    QUEUED = "queued"  # submitted by the technician, waiting for AI processing
    PROCESSING = "processing"
    NEEDS_REVIEW = "needs_review"  # AI draft ready for the office
    APPROVED = "approved"  # approved by the office, waiting to sync
    SYNCING = "syncing"
    SYNCED = "synced"  # written to the field service system
    FAILED = "failed"  # gave up; the reason is recorded and a person can retry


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


class Closeout(Base):
    """What the technician submitted for a work order, and everything derived from it."""

    __tablename__ = "closeouts"

    id: Mapped[int] = mapped_column(primary_key=True)
    # One closeout per work order; return visits are new work orders in the FSM.
    work_order_id: Mapped[int] = mapped_column(ForeignKey("work_orders.id"), unique=True)
    status: Mapped[CloseoutStatus] = mapped_column(
        Enum(
            CloseoutStatus,
            native_enum=False,
            create_constraint=True,
            length=32,
            values_callable=lambda statuses: [status.value for status in statuses],
        ),
        default=CloseoutStatus.QUEUED,
    )
    audio_file: Mapped[str] = mapped_column(String(64))
    submitted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    work_order: Mapped[WorkOrder] = relationship()
    photos: Mapped[list[Photo]] = relationship(
        order_by="Photo.position", cascade="all, delete-orphan"
    )


class Photo(Base):
    __tablename__ = "photos"
    __table_args__ = (UniqueConstraint("closeout_id", "position"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    closeout_id: Mapped[int] = mapped_column(ForeignKey("closeouts.id", ondelete="CASCADE"))
    position: Mapped[int]
    file: Mapped[str] = mapped_column(String(64))
