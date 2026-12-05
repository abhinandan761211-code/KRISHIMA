"""Crop calendar activities (Phase 14).

One row per scheduled farm task — sowing, irrigation, fertilization, harvesting or
anything else — attached to a crop cycle (and therefore to a farm and a farmer).

Lifecycle::

    planned ──reschedule──> planned (same row, new planned_date)
    planned ──complete────> completed (actual_date + completion_note, once)
    planned ──cancel──────> cancelled

* ``completed_at`` is set exactly once: completing is idempotent, and a completed
  activity can never be completed a second time into a different record.
* ``cancelled`` rows stay in the crop history (nothing is deleted).
* The calendar views (today / upcoming / overdue) compare ``planned_date`` with the
  **India calendar date**, which the service computes — the database stays UTC-only.
"""

from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    String,
    Text,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

# Kept beside the model so the API, the CHECK constraint and the UI agree.
ACTIVITY_TYPES: tuple[str, ...] = ("sowing", "irrigation", "fertilization", "harvesting", "other")
ACTIVITY_STATUSES: tuple[str, ...] = ("planned", "completed", "cancelled")

_TYPE_SQL = "activity_type IN (" + ", ".join(f"'{t}'" for t in ACTIVITY_TYPES) + ")"
_STATUS_SQL = "status IN (" + ", ".join(f"'{s}'" for s in ACTIVITY_STATUSES) + ")"


class CropActivity(Base):
    __tablename__ = "crop_activities"
    __table_args__ = (
        CheckConstraint(_TYPE_SQL, name="type_allowed"),
        CheckConstraint(_STATUS_SQL, name="status_allowed"),
        # A completed activity always records when it actually happened.
        CheckConstraint(
            "status <> 'completed' OR (actual_date IS NOT NULL AND completed_at IS NOT NULL)",
            name="completed_requires_actual_date",
        ),
        CheckConstraint(
            "status = 'completed' OR actual_date IS NULL",
            name="actual_date_only_when_completed",
        ),
        # A cancellation always records when it was cancelled.
        CheckConstraint(
            "status <> 'cancelled' OR cancelled_at IS NOT NULL", name="cancelled_requires_timestamp"
        ),
        Index("ix_crop_activities_cycle_id", "cycle_id", "planned_date"),
        Index("ix_crop_activities_farmer_id", "farmer_id", "planned_date"),
        Index("ix_crop_activities_farm_id", "farm_id", "planned_date"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    cycle_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("crop_cycles.id", ondelete="CASCADE"), nullable=False
    )
    # Denormalised so ownership and the calendar filters never join through two tables.
    farm_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("farms.id", ondelete="CASCADE"), nullable=False
    )
    farmer_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )

    activity_type: Mapped[str] = mapped_column(String(16), nullable=False)
    # Date-only: a farm task happens on a calendar day, not at an instant.
    planned_date: Mapped[date] = mapped_column(Date, nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    status: Mapped[str] = mapped_column(String(12), nullable=False, server_default="planned")

    actual_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    completion_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )
