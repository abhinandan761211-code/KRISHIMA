"""Operator-led equipment service quotes (e.g. drone spraying).

Some equipment is not rented by a farmer to drive away — a **drone sprayer** is flown by the
operator's pilot as a paid service. Booking it like a tractor by the hour/day would be wrong:
the work is scoped (area in acres), scheduled, and priced by the operator.

This table is the quote → accept handshake for those services:

* a farmer submits a **service request** (equipment, acreage, preferred date, notes);
* the owning operator replies with a **fixed price quote** on that request;
* the farmer accepts the quote, which creates the booking (an ``equipment_rental`` row at the
  quoted amount, confirmed against the calendar) — exactly one order, once.

A request is ``requested`` until quoted, ``quoted`` until decided, then ``accepted`` or
``declined``; the operator may ``cancel`` a request that was never accepted.
"""

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Numeric,
    String,
    Text,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.equipment_service import SERVICE_QUOTE_STATUSES
from app.db.base import Base

MONEY = Numeric(16, 2)
_ACRES = Numeric(12, 3)

_STATUS_SQL = "status IN (" + ", ".join(f"'{s}'" for s in SERVICE_QUOTE_STATUSES) + ")"


class ServiceQuote(Base):
    __tablename__ = "service_quotes"
    __table_args__ = (
        CheckConstraint("acres > 0", name="acres_positive"),
        CheckConstraint(_STATUS_SQL, name="status_allowed"),
        CheckConstraint("quoted_amount IS NULL OR quoted_amount > 0", name="quoted_amount_positive"),
        Index("ix_service_quotes_equipment_id", "equipment_id"),
        Index("ix_service_quotes_requester_id", "requester_id"),
        Index("ix_service_quotes_owner_id", "owner_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    equipment_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("equipment.id", ondelete="RESTRICT"), nullable=False
    )
    requester_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    owner_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )

    # Snapshots so the request reads on its own even if the machine is renamed.
    equipment_name: Mapped[str] = mapped_column(String(120), nullable=False)
    district: Mapped[str] = mapped_column(String(96), nullable=False)

    acres: Mapped[Decimal] = mapped_column(_ACRES, nullable=False)
    requested_date: Mapped[date] = mapped_column(Date, nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    status: Mapped[str] = mapped_column(String(12), nullable=False, server_default="requested")
    quoted_amount: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    quote_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    quoted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # The booking produced by accepting (an equipment_rental), if any.
    rental_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("equipment_rentals.id", ondelete="SET NULL"), nullable=True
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
