"""SQLAlchemy model for buyer purchase requests (Phase 19).

One row per request a Buyer or Retailer posts: the crop they want, how much, where, the
most they will pay per kg, and the date they need it by.

Quantities are stored in kg (``quantity_kg``) with the entered value/unit kept for display,
exactly like listings. A request is ``open`` until its requester closes it; whether it is
still *worth showing to farmers* depends on ``required_by`` and the India calendar date, and
is decided in the service rather than stored (see :mod:`app.core.purchase`).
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

from app.core.purchase import REQUEST_STATUSES
from app.models.crop_listing import PRICE_PER_KG, QUANTITY_KG

_STATUS_SQL = "status IN (" + ", ".join(f"'{s}'" for s in REQUEST_STATUSES) + ")"


class PurchaseRequest(Base):
    __tablename__ = "purchase_requests"
    __table_args__ = (
        CheckConstraint("quantity_kg > 0", name="quantity_positive"),
        CheckConstraint("max_price_per_kg > 0", name="price_positive"),
        CheckConstraint(_STATUS_SQL, name="status_allowed"),
        CheckConstraint("unit IN ('kg', 'quintal')", name="unit_allowed"),
        # Search is status + crop + district, so that is the index worth having.
        Index("ix_purchase_requests_search", "status", "crop", "district"),
        Index("ix_purchase_requests_requester_id", "requester_id"),
        Index("ix_purchase_requests_required_by", "required_by"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    # The Buyer or Retailer who posted it. Ownership is scoped by this column.
    requester_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )

    crop: Mapped[str] = mapped_column(String(64), nullable=False)
    # Stored lower-cased/trimmed, like listings, so search is exact and stable.
    district: Mapped[str] = mapped_column(String(96), nullable=False)

    # Canonical quantity in kg; the entered value/unit is kept for display.
    quantity_kg: Mapped[Decimal] = mapped_column(QUANTITY_KG, nullable=False)
    input_quantity: Mapped[Decimal] = mapped_column(QUANTITY_KG, nullable=False)
    input_unit: Mapped[str] = mapped_column(String(16), nullable=False)

    # The ceiling this requester will pay, INR per kg.
    max_price_per_kg: Mapped[Decimal] = mapped_column(PRICE_PER_KG, nullable=False)

    # Date-only: the requester needs the goods by this calendar day (India).
    required_by: Mapped[date] = mapped_column(Date, nullable=False)

    status: Mapped[str] = mapped_column(String(8), nullable=False, server_default="open")
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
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
