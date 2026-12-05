"""SQLAlchemy model for harvest lots (Phase 15).

A harvest lot records what a farmer actually picked from one crop cycle. Listings draw
their stock from a lot, so a farmer can never list more than they harvested.

Quantities are stored in kilograms (``quantity_kg``) with the entered unit kept for
display (``input_quantity`` / ``input_unit``), exactly like ``crop_listings``.

``allocated_kg`` is the kg currently held by the lot's **live** listings. It is
maintained by :mod:`app.services.harvest` and always satisfies
``0 <= allocated_kg <= quantity_kg``, enforced by a CHECK constraint.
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
    String,
    Text,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

from app.models.crop_listing import QUANTITY_KG  # noqa: F401  (re-used numeric type)


class HarvestLot(Base):
    __tablename__ = "harvest_lots"
    __table_args__ = (
        CheckConstraint("quantity_kg > 0", name="quantity_positive"),
        CheckConstraint("allocated_kg >= 0", name="allocated_non_negative"),
        CheckConstraint("allocated_kg <= quantity_kg", name="allocated_within_quantity"),
        CheckConstraint("grade IN ('A', 'B', 'C')", name="grade_allowed"),
        Index("ix_harvest_lots_farmer_id", "farmer_id"),
        Index("ix_harvest_lots_cycle_id", "cycle_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    # The crop cycle this produce came from. Kept for history and ownership; the lot
    # itself is scoped by the denormalised ``farmer_id``.
    cycle_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("crop_cycles.id", ondelete="CASCADE"), nullable=False
    )
    # Denormalised owner, so ownership checks never join through the cycle and farm.
    farmer_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )

    crop: Mapped[str] = mapped_column(String(64), nullable=False)
    grade: Mapped[str] = mapped_column(String(1), nullable=False)
    # Date-only: a harvest happens on a calendar day, not at an instant.
    harvest_date: Mapped[date] = mapped_column(Date, nullable=False)

    # Canonical inventory quantity in kilograms; the input unit is kept for display.
    quantity_kg: Mapped[Decimal] = mapped_column(QUANTITY_KG, nullable=False)
    input_quantity: Mapped[Decimal] = mapped_column(QUANTITY_KG, nullable=False)
    input_unit: Mapped[str] = mapped_column(String(16), nullable=False)
    # Kg currently held by this lot's live listings.
    allocated_kg: Mapped[Decimal] = mapped_column(
        QUANTITY_KG, nullable=False, server_default="0"
    )

    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    @property
    def available_kg(self) -> Decimal:
        """Kg of this lot still free to list (not held by any live listing)."""
        return Decimal(self.quantity_kg) - Decimal(self.allocated_kg)
