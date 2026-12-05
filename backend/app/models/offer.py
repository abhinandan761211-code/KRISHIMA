"""SQLAlchemy model for farmer offers on purchase requests (Phase 20).

One row per proposal from a farmer against a buyer's request. An offer records **which
listing** the farmer is offering from, so the buyer can see the pickup district and the
farmer's own stock position, and so accepting later can reserve the right stock.

Nothing here moves inventory: ``available_kg`` on the listing is untouched by an offer.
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

from app.core.offer import COUNTER_STATUSES, OFFER_STATUSES
from app.db.base import Base
from app.models.crop_listing import PRICE_PER_KG, QUANTITY_KG

_STATUS_SQL = "status IN (" + ", ".join(f"'{s}'" for s in OFFER_STATUSES) + ")"


class PurchaseOffer(Base):
    __tablename__ = "purchase_offers"
    __table_args__ = (
        CheckConstraint("quantity_kg > 0", name="quantity_positive"),
        CheckConstraint("price_per_kg > 0", name="price_positive"),
        CheckConstraint(_STATUS_SQL, name="status_allowed"),
        # One *pending* offer per farmer per request. Partial index so declined/withdrawn
        # history rows never block a later proposal.
        Index(
            "uq_purchase_offers_one_pending",
            "request_id",
            "farmer_id",
            unique=True,
            postgresql_where=text("status = 'pending'"),
        ),
        Index("ix_purchase_offers_request_id", "request_id"),
        Index("ix_purchase_offers_farmer_id", "farmer_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    request_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("purchase_requests.id", ondelete="CASCADE"), nullable=False
    )
    farmer_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    # The farmer's own listing the offer is made from.
    listing_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("crop_listings.id", ondelete="RESTRICT"), nullable=False
    )

    # Snapshot of the listing's pickup district, so the buyer sees where the goods are even
    # if the listing is edited later.
    district: Mapped[str] = mapped_column(String(96), nullable=False)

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


_COUNTER_STATUS_SQL = "status IN (" + ", ".join(f"'{s}'" for s in COUNTER_STATUSES) + ")"


class OfferCounter(Base):
    """A buyer's price-only counter-offer on one pending farmer offer.

    The original rate is kept on the offer; this row holds the **proposed** rate, so the
    history shows both what the farmer asked and what the buyer offered. Agreeing does not
    rewrite the offer's price: it writes a **new** pending offer at the proposed rate and
    marks the original ``superseded``, so no rate that was ever in effect is lost.

    One row is enough per negotiation: the buyer has at most one ``open`` counter per offer
    (partial unique index), and a re-proposal after a decline is a new row, which keeps the
    full exchange as history.
    """

    __tablename__ = "offer_counters"
    __table_args__ = (
        CheckConstraint("proposed_price_per_kg > 0", name="ck_offer_counters_price_positive"),
        CheckConstraint(_COUNTER_STATUS_SQL, name="ck_offer_counters_status_allowed"),
        # At most one *open* counter per offer, enforced by the database under contention.
        Index(
            "uq_offer_counters_one_open",
            "offer_id",
            unique=True,
            postgresql_where=text("status = 'open'"),
        ),
        Index("ix_offer_counters_offer_id", "offer_id"),
        Index("ix_offer_counters_request_id", "request_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    offer_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("purchase_offers.id", ondelete="CASCADE"), nullable=False
    )
    # Denormalised so the request lock can find the counter without joining the offer.
    request_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("purchase_requests.id", ondelete="CASCADE"), nullable=False
    )
    buyer_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    farmer_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    # The farmer's rate when the counter was made, snapshotted so this row reads on its own.
    original_price_per_kg: Mapped[Decimal] = mapped_column(PRICE_PER_KG, nullable=False)
    proposed_price_per_kg: Mapped[Decimal] = mapped_column(PRICE_PER_KG, nullable=False)
    # Price-only: copied from the offer, so the agreed offer keeps the same quantity.
    quantity_kg: Mapped[Decimal] = mapped_column(QUANTITY_KG, nullable=False)
    message: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(12), nullable=False, server_default="open")
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decided_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    # The pending offer created when the farmer agreed (null until then).
    agreed_offer_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("purchase_offers.id", ondelete="SET NULL"), nullable=True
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
