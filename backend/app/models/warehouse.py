"""SQLAlchemy models for warehouse storage listings and bookings (Phase 5A).

Bookings use half-open date ranges ``[start_date, end_date)``: the start day is
inclusive and the end day is exclusive. Capacity is enforced against *concurrent*
occupancy, which is derived from confirmed bookings at confirmation time — see
``app/core/capacity.py``.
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

# Storage capacity in kg, matching crop listing precision.
CAPACITY_KG = Numeric(14, 3)
# INR per kg per day.
DAILY_RATE = Numeric(10, 2)
# Booking money: quantity x rate x days, can be large.
TOTAL_AMOUNT = Numeric(16, 2)


class Warehouse(Base):
    __tablename__ = "warehouses"
    __table_args__ = (
        CheckConstraint("capacity_kg > 0", name="capacity_positive"),
        CheckConstraint("rate_per_kg_per_day > 0", name="rate_positive"),
        CheckConstraint("storage_type IN ('dry', 'cold')", name="storage_type_allowed"),
        Index("ix_warehouses_search", "is_active", "district", "storage_type"),
        Index("ix_warehouses_operator_id", "operator_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    operator_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Stored lower-cased/trimmed so exact search is stable, like crop listings.
    district: Mapped[str] = mapped_column(String(96), nullable=False)
    storage_type: Mapped[str] = mapped_column(String(8), nullable=False)
    capacity_kg: Mapped[Decimal] = mapped_column(CAPACITY_KG, nullable=False)
    rate_per_kg_per_day: Mapped[Decimal] = mapped_column(DAILY_RATE, nullable=False)
    is_active: Mapped[bool] = mapped_column(nullable=False, server_default="true")

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    bookings: Mapped[list["WarehouseBooking"]] = relationship(back_populates="warehouse")


class WarehouseBooking(Base):
    __tablename__ = "warehouse_bookings"
    __table_args__ = (
        CheckConstraint("quantity_kg > 0", name="quantity_positive"),
        CheckConstraint("rate_per_kg_per_day > 0", name="rate_positive"),
        CheckConstraint("total_amount >= 0", name="total_non_negative"),
        # Half-open range must be non-empty: start inclusive, end exclusive.
        CheckConstraint("end_date > start_date", name="date_range_valid"),
        CheckConstraint(
            "status IN ('requested', 'confirmed', 'cancelled')", name="status_allowed"
        ),
        Index("ix_bookings_warehouse_dates", "warehouse_id", "status", "start_date", "end_date"),
        Index("ix_bookings_requester_id", "requester_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("warehouses.id", ondelete="RESTRICT"), nullable=False
    )
    requester_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )

    # Denormalised for stable display even if the warehouse is renamed later.
    warehouse_name: Mapped[str] = mapped_column(String(120), nullable=False)

    quantity_kg: Mapped[Decimal] = mapped_column(CAPACITY_KG, nullable=False)
    # Quoted at request time.
    rate_per_kg_per_day: Mapped[Decimal] = mapped_column(DAILY_RATE, nullable=False)
    total_amount: Mapped[Decimal] = mapped_column(TOTAL_AMOUNT, nullable=False)

    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)

    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="requested")
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_by: Mapped[str | None] = mapped_column(String(16), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    warehouse: Mapped[Warehouse] = relationship(back_populates="bookings")
