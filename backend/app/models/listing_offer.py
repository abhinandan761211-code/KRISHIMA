"""Buyer offers on crop listings, and the farmer's counters (Sell My Crops).

This is the **inverse** of the purchase-request negotiation in :mod:`app.models.offer`:

* there, a **buyer posts a request** and **farmers** send offers;
* here, a **farmer publishes a listing** and **buyers** send offers to buy it.

The buyer names a quantity and a proposed INR/kg. The farmer may accept (which creates the
order and reserves stock, atomically — see :func:`app.services.listing_offer.accept_offer`) or
send a **price-only counter** at a revised rate. The buyer agrees (which writes a new pending
offer at the countered rate and supersedes the original) or declines (which returns the
original offer to pending).

Nothing here moves inventory: ``available_kg`` is untouched by an offer or a counter. Only
acceptance reserves, and it does so exactly once (the unique ``offer_id`` on ``orders``).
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
    String,
    Text,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.listing_offer import LISTING_COUNTER_STATUSES, LISTING_OFFER_STATUSES
from app.db.base import Base
from app.models.crop_listing import PRICE_PER_KG, QUANTITY_KG

_OFFER_STATUS_SQL = "status IN (" + ", ".join(f"'{s}'" for s in LISTING_OFFER_STATUSES) + ")"
_COUNTER_STATUS_SQL = "status IN (" + ", ".join(f"'{s}'" for s in LISTING_COUNTER_STATUSES) + ")"


class ListingOffer(Base):
    """A buyer's proposal to buy a quantity of a farmer's listing at a proposed rate."""

    __tablename__ = "listing_offers"
    __table_args__ = (
        CheckConstraint("quantity_kg > 0", name="quantity_positive"),
        CheckConstraint("price_per_kg > 0", name="price_positive"),
        CheckConstraint(_OFFER_STATUS_SQL, name="status_allowed"),
        # One *pending* offer per buyer per listing. A partial index so declined/withdrawn
        # history rows never block a later proposal.
        Index(
            "uq_listing_offers_one_pending",
            "listing_id",
            "buyer_id",
            unique=True,
            postgresql_where=text("status = 'pending'"),
        ),
        Index("ix_listing_offers_listing_id", "listing_id"),
        Index("ix_listing_offers_buyer_id", "buyer_id"),
        Index("ix_listing_offers_farmer_id", "farmer_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    listing_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("crop_listings.id", ondelete="CASCADE"), nullable=False
    )
    buyer_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    # The owning farmer, denormalised so "offers on my listings" needs no join.
    farmer_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )

    quantity_kg: Mapped[Decimal] = mapped_column(QUANTITY_KG, nullable=False)
    price_per_kg: Mapped[Decimal] = mapped_column(PRICE_PER_KG, nullable=False)

    status: Mapped[str] = mapped_column(String(12), nullable=False, server_default="pending")
    message: Mapped[str | None] = mapped_column(Text, nullable=True)

    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decided_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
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


class ListingOfferCounter(Base):
    """A farmer's price-only counter on one pending buyer offer.

    Mirrors :class:`app.models.offer.OfferCounter` but in the other direction: the farmer
    proposes a different INR/kg for the same quantity. Agreeing writes a **new pending offer**
    at the proposed rate and marks the original ``superseded``, so no rate is lost to history.

    The partial unique index allows at most one ``open`` counter per offer, enforced by the
    database under contention.
    """

    __tablename__ = "listing_offer_counters"
    __table_args__ = (
        CheckConstraint("proposed_price_per_kg > 0", name="price_positive"),
        CheckConstraint(_COUNTER_STATUS_SQL, name="status_allowed"),
        Index(
            "uq_listing_offer_counters_one_open",
            "offer_id",
            unique=True,
            postgresql_where=text("status = 'open'"),
        ),
        Index("ix_listing_offer_counters_offer_id", "offer_id"),
        Index("ix_listing_offer_counters_listing_id", "listing_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    offer_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("listing_offers.id", ondelete="CASCADE"), nullable=False
    )
    # Denormalised so the offer lock can find the counter without joining the offer.
    listing_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("crop_listings.id", ondelete="CASCADE"), nullable=False
    )
    farmer_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    buyer_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    # The buyer's rate when the counter was made, snapshotted so this row reads on its own.
    original_price_per_kg: Mapped[Decimal] = mapped_column(PRICE_PER_KG, nullable=False)
    proposed_price_per_kg: Mapped[Decimal] = mapped_column(PRICE_PER_KG, nullable=False)
    quantity_kg: Mapped[Decimal] = mapped_column(QUANTITY_KG, nullable=False)
    message: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(12), nullable=False, server_default="open")
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decided_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    # The pending offer created when the buyer agreed (null until then).
    agreed_offer_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("listing_offers.id", ondelete="SET NULL"), nullable=True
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
