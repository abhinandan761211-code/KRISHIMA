"""SQLAlchemy model for crop listings (Phase 2)."""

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
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

# NUMERIC(14, 3) holds up to 99,999,999,999.999 kg — far beyond any single lot.
QUANTITY_KG = Numeric(14, 3)
# NUMERIC(12, 2) for INR per kg (e.g. 18.50).
PRICE_PER_KG = Numeric(12, 2)


class CropListing(Base):
    __tablename__ = "crop_listings"
    __table_args__ = (
        CheckConstraint("quantity_kg > 0", name="quantity_positive"),
        CheckConstraint("available_kg >= 0", name="available_non_negative"),
        CheckConstraint("available_kg <= quantity_kg", name="available_within_quantity"),
        CheckConstraint("price_per_kg > 0", name="price_positive"),
        CheckConstraint("grade IN ('A', 'B', 'C')", name="grade_allowed"),
        CheckConstraint("status IN ('active', 'closed')", name="status_allowed"),
        Index("ix_crop_listings_search", "status", "crop", "district"),
        Index("ix_crop_listings_farmer_id", "farmer_id"),
        Index("ix_crop_listings_harvest_lot_id", "harvest_lot_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    farmer_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )

    crop: Mapped[str] = mapped_column(String(64), nullable=False)
    grade: Mapped[str] = mapped_column(String(1), nullable=False)
    # District names are stored lower-cased/trimmed so search is exact and stable.
    district: Mapped[str] = mapped_column(String(96), nullable=False)

    # Canonical inventory quantity in kilograms; the input unit is kept for display.
    quantity_kg: Mapped[Decimal] = mapped_column(QUANTITY_KG, nullable=False)
    available_kg: Mapped[Decimal] = mapped_column(QUANTITY_KG, nullable=False)
    input_quantity: Mapped[Decimal] = mapped_column(QUANTITY_KG, nullable=False)
    input_unit: Mapped[str] = mapped_column(String(16), nullable=False)

    # INR per kg.
    price_per_kg: Mapped[Decimal] = mapped_column(PRICE_PER_KG, nullable=False)

    # Optional harvest lot this listing draws its stock from (Phase 15). Nullable so
    # listings created before harvest lots, and direct/offline listings, stay valid.
    harvest_lot_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("harvest_lots.id", ondelete="SET NULL"), nullable=True
    )
    # Kg this listing currently holds from its lot. For an active linked listing that is
    # the full quantity; once closed it is only the confirmed + delivered amount, so
    # closing releases the rest back to the lot (see app.services.harvest).
    allocated_kg: Mapped[Decimal] = mapped_column(
        QUANTITY_KG, nullable=False, server_default="0"
    )

    pickup_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="active")
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )
