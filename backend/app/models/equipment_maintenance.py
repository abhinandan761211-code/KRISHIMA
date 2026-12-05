"""Equipment maintenance blocks (Phase 31).

An owner blocks dates on their own machine for maintenance. Dates are **half-open**
``[start_date, end_date)`` like rentals, so a block may end on the day a rental begins.

Statuses:

* ``scheduled`` — the machine is unavailable for these dates;
* ``cancelled`` — released; the row stays in the owner's history rather than being deleted.

``reason`` is internal: it is returned to the owner and never to a renter, so a farmer
seeing an unavailable date learns nothing about what is wrong with the machine.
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

MAINTENANCE_STATUSES = ("scheduled", "cancelled")


class EquipmentMaintenance(Base):
    __tablename__ = "equipment_maintenance"
    __table_args__ = (
        # Half-open range must be non-empty: start inclusive, end exclusive.
        CheckConstraint("end_date > start_date", name="ck_equipment_maintenance_range_valid"),
        CheckConstraint(
            "status IN ('scheduled', 'cancelled')",
            name="ck_equipment_maintenance_status_allowed",
        ),
        CheckConstraint(
            "length(btrim(reason)) > 0", name="ck_equipment_maintenance_reason_not_blank"
        ),
        Index("ix_equipment_maintenance_equipment_dates", "equipment_id", "status", "start_date", "end_date"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    equipment_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("equipment.id", ondelete="CASCADE"), nullable=False
    )
    # Copied from the equipment so the owner's list needs no join.
    owner_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    # Internal note. Never shown to a renter.
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(
        String(12), nullable=False, server_default="scheduled"
    )
    cancelled_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )
