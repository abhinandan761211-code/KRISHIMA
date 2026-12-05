"""Physical stock: received crop lots and their inward/outward movements.

A **lot** is one crop, of one grade, received against one confirmed booking. Its
remaining stock is ``received_kg`` minus the sum of its outward movements — derived, so
there is no running balance to drift out of step with the movement history.

Capacity has two separate ceilings, both checked when stock arrives:

* the **booking's** reserved ``quantity_kg`` — a lot may not hold more than the storage
  the customer actually booked, across all its lots;
* the **warehouse's** physical ``capacity_kg`` — the sum of everything physically stored
  there right now, including stock that outlived the booking it arrived under.

Movements are append-only. ``idempotency_key`` (per operator) makes a retried receipt or
dispatch return the original movement instead of storing the goods twice.
"""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Numeric,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

# Kilograms, matching warehouse capacity and crop-listing precision.
QUANTITY_KG = Numeric(14, 3)

CROP_GRADES = ("A", "B", "C")
MOVEMENT_DIRECTIONS = ("in", "out")


class StockLot(Base):
    """A received crop lot sitting in a warehouse against one confirmed booking."""

    __tablename__ = "warehouse_stock_lots"
    __table_args__ = (
        CheckConstraint("received_kg > 0", name="ck_stock_lots_received_positive"),
        CheckConstraint("grade IN ('A', 'B', 'C')", name="ck_stock_lots_grade_allowed"),
        CheckConstraint("length(btrim(crop)) > 0", name="ck_stock_lots_crop_not_blank"),
        Index("ix_stock_lots_warehouse_id", "warehouse_id"),
        Index("ix_stock_lots_booking_id", "booking_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    # RESTRICT: a booking with stock recorded against it must not disappear.
    booking_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("warehouse_bookings.id", ondelete="RESTRICT"), nullable=False
    )
    warehouse_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("warehouses.id", ondelete="RESTRICT"), nullable=False
    )
    # Denormalised so a customer's own stock is readable without joining the warehouse.
    requester_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    crop: Mapped[str] = mapped_column(String(64), nullable=False)
    grade: Mapped[str] = mapped_column(String(1), nullable=False)
    received_kg: Mapped[Decimal] = mapped_column(QUANTITY_KG, nullable=False)
    received_by: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    movements: Mapped[list["StockMovement"]] = relationship(
        back_populates="lot", cascade="all, delete-orphan"
    )


class StockMovement(Base):
    """One inward or outward movement of a lot. Append-only."""

    __tablename__ = "warehouse_stock_movements"
    __table_args__ = (
        CheckConstraint("quantity_kg > 0", name="ck_stock_movements_quantity_positive"),
        CheckConstraint(
            "direction IN ('in', 'out')", name="ck_stock_movements_direction_allowed"
        ),
        # A retried submission returns the first movement instead of storing it twice.
        UniqueConstraint(
            "actor_id",
            "idempotency_key",
            name="uq_stock_movements_actor_idempotency_key",
        ),
        Index("ix_stock_movements_lot_id", "lot_id"),
        Index("ix_stock_movements_warehouse_id", "warehouse_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    lot_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("warehouse_stock_lots.id", ondelete="CASCADE"), nullable=False
    )
    # Copied from the lot so warehouse-wide totals need no join.
    warehouse_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("warehouses.id", ondelete="RESTRICT"), nullable=False
    )
    booking_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("warehouse_bookings.id", ondelete="RESTRICT"), nullable=False
    )
    requester_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    direction: Mapped[str] = mapped_column(String(3), nullable=False)
    quantity_kg: Mapped[Decimal] = mapped_column(QUANTITY_KG, nullable=False)
    # Who performed it: the warehouse operator.
    actor_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    idempotency_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    lot: Mapped[StockLot] = relationship(back_populates="movements")
