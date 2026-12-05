"""SQLAlchemy models for equipment listings and rentals (Phase 5C).

One listing == one physical machine, so confirmed rentals are mutually exclusive over
time. Locking is on the **equipment** row (see ``app/services/equipment.py``), which
serialises confirm, cancel, and listing status changes for that machine.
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
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

# INR per day.
DAILY_RATE = Numeric(10, 2)
TOTAL_AMOUNT = Numeric(16, 2)


class Equipment(Base):
    __tablename__ = "equipment"
    __table_args__ = (
        CheckConstraint("daily_rate > 0", name="daily_rate_positive"),
        CheckConstraint("hourly_rate IS NULL OR hourly_rate > 0", name="hourly_rate_positive"),
        CheckConstraint(
            "minimum_hours IS NULL OR minimum_hours > 0", name="minimum_hours_positive"
        ),
        CheckConstraint("status IN ('active', 'paused')", name="status_allowed"),
        CheckConstraint(
            "pricing_unit IN ('day', 'hour')", name="pricing_unit_allowed"
        ),
        Index("ix_equipment_search", "status", "equipment_type", "district"),
        Index("ix_equipment_owner_id", "owner_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    owner_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    equipment_type: Mapped[str] = mapped_column(String(24), nullable=False)
    # Lower-cased/trimmed, like every other district field in the API.
    district: Mapped[str] = mapped_column(String(96), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    daily_rate: Mapped[Decimal] = mapped_column(DAILY_RATE, nullable=False)
    # Hourly pricing is optional and independent of the daily rate, so an owner may offer
    # both. A booking is priced by whichever unit the renter picks.
    hourly_rate: Mapped[Decimal | None] = mapped_column(DAILY_RATE, nullable=True)
    # The smallest billable block for an hourly booking (e.g. a 4-hour minimum).
    minimum_hours: Mapped[int | None] = mapped_column(nullable=True)
    status: Mapped[str] = mapped_column(String(8), nullable=False, server_default="active")

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    rentals: Mapped[list["EquipmentRental"]] = relationship(back_populates="equipment")


class EquipmentRental(Base):
    __tablename__ = "equipment_rentals"
    __table_args__ = (
        CheckConstraint("daily_rate > 0", name="daily_rate_positive"),
        CheckConstraint("total_amount >= 0", name="total_non_negative"),
        # Half-open range must be non-empty.
        CheckConstraint("end_date > start_date", name="date_range_valid"),
        CheckConstraint(
            "status IN ('requested', 'confirmed', 'completed', 'cancelled')",
            name="status_allowed",
        ),
        CheckConstraint(
            "cancelled_by IS NULL OR cancelled_by IN ('owner', 'renter')",
            name="cancelled_by_allowed",
        ),
        CheckConstraint(
            "pricing_unit IS NULL OR pricing_unit IN ('day', 'hour')",
            name="pricing_unit_allowed",
        ),
        CheckConstraint(
            "rented_hours IS NULL OR rented_hours > 0", name="rented_hours_positive"
        ),
        Index("ix_rentals_equipment_dates", "equipment_id", "status", "start_date", "end_date"),
        Index("ix_rentals_renter_id", "renter_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    equipment_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("equipment.id", ondelete="RESTRICT"), nullable=False
    )
    renter_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    owner_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )

    # Snapshot for stable display/quoting even if the listing is renamed or re-priced.
    equipment_name: Mapped[str] = mapped_column(String(120), nullable=False)
    equipment_type: Mapped[str] = mapped_column(String(24), nullable=False)
    district: Mapped[str] = mapped_column(String(96), nullable=False)

    # Quote captured at request time.
    daily_rate: Mapped[Decimal] = mapped_column(DAILY_RATE, nullable=False)
    total_amount: Mapped[Decimal] = mapped_column(TOTAL_AMOUNT, nullable=False)
    # Hourly booking, when the renter chose the hourly rate. ``pricing_unit`` records which
    # basis produced ``total_amount``; existing (pre-hourly) rows keep ``NULL``/day meaning.
    pricing_unit: Mapped[str | None] = mapped_column(String(8), nullable=True)
    hourly_rate: Mapped[Decimal | None] = mapped_column(DAILY_RATE, nullable=True)
    rented_hours: Mapped[int | None] = mapped_column(nullable=True)

    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)

    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="requested")
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_by: Mapped[str | None] = mapped_column(String(8), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    equipment: Mapped[Equipment] = relationship(back_populates="rentals")
