"""SQLAlchemy models for orders and shipments (Phase 3).

Status machines (kept deliberately separate):

``orders.status``
    requested -> confirmed -> completed
    requested -> cancelled        (by buyer/farmer before pickup)
    confirmed -> cancelled        (by buyer/farmer before pickup; releases stock)

``shipments.status``
    assigned -> picked_up -> in_transit -> delivered
    (any pre-delivery state) -> cancelled  (only when the order is cancelled)

The order becomes ``completed`` when its shipment becomes ``delivered``.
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
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

from app.models.crop_listing import PRICE_PER_KG, QUANTITY_KG  # noqa: F401  (re-used types)


class Order(Base):
    __tablename__ = "orders"
    __table_args__ = (
        CheckConstraint("quantity_kg > 0", name="quantity_positive"),
        CheckConstraint("price_per_kg > 0", name="price_positive"),
        CheckConstraint(
            "total_amount >= 0", name="total_amount_non_negative"
        ),
        CheckConstraint(
            "status IN ('requested', 'confirmed', 'completed', 'cancelled')",
            name="status_allowed",
        ),
        CheckConstraint(
            "cancelled_at IS NULL OR cancelled_by IS NOT NULL", name="cancel_actor_required"
        ),
        CheckConstraint(
            "cancelled_by IS NULL OR cancelled_by IN ('buyer', 'farmer')", name="cancel_actor_allowed"
        ),
        Index("ix_orders_buyer_id", "buyer_id"),
        Index("ix_orders_listing_id", "listing_id"),
        Index("ix_orders_farmer_id", "farmer_id"),
        UniqueConstraint("buyer_id", "idempotency_key", name="uq_orders_buyer_idempotency_key"),
        CheckConstraint("grade IS NULL OR grade IN ('A', 'B', 'C')", name="grade_allowed"),
        # One order per accepted offer: the database, not just the code, prevents a retry
        # from reserving stock twice.
        UniqueConstraint("offer_id", name="uq_orders_offer_id"),
        # Sell My Crops: one order per accepted *listing* offer, likewise unique so a
        # retried acceptance can never reserve the same stock twice.
        UniqueConstraint(
            "listing_offer_id", name="uq_orders_listing_offer_id"
        ),
        Index("ix_orders_request_id", "request_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    listing_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("crop_listings.id", ondelete="RESTRICT"), nullable=False
    )
    farmer_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    buyer_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )

    crop: Mapped[str] = mapped_column(String(64), nullable=False)
    district: Mapped[str] = mapped_column(String(96), nullable=False)

    # Requested quantity, always normalised to kg.
    quantity_kg: Mapped[Decimal] = mapped_column(QUANTITY_KG, nullable=False)
    # Price shown on the listing when the request was placed (INR per kg).
    price_per_kg: Mapped[Decimal] = mapped_column(PRICE_PER_KG, nullable=False)
    total_amount: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False)

    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="requested")

    # Nullable only so historical rows (pre-0008) and raw inserts stay valid; every
    # order created through the API snapshots the listing grade.
    grade: Mapped[str | None] = mapped_column(String(1), nullable=True)
    # Caller-supplied key that makes order creation safe to retry; unique per buyer.
    idempotency_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # Phase 21: the accepted offer this order came from, if any. Unique so a retried
    # acceptance can never create a second order for the same offer.
    offer_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("purchase_offers.id", ondelete="SET NULL"), nullable=True
    )
    # Sell My Crops: the accepted buyer offer on a listing this order came from, if any.
    # Distinct from ``offer_id`` (a farmer offer on a purchase request); unique so a retried
    # acceptance returns the original order instead of reserving stock again.
    listing_offer_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("listing_offers.id", ondelete="SET NULL"), nullable=True
    )
    # Phase 21: the purchase request this order fulfils, if it came from an offer.
    request_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("purchase_requests.id", ondelete="SET NULL"), nullable=True
    )

    requested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_by: Mapped[str | None] = mapped_column(String(16), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class OrderStatusHistory(Base):
    __tablename__ = "order_status_history"
    __table_args__ = (Index("ix_order_status_history_order_id", "order_id"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    order_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("orders.id", ondelete="CASCADE"), nullable=False
    )
    from_status: Mapped[str | None] = mapped_column(String(16), nullable=True)
    to_status: Mapped[str] = mapped_column(String(16), nullable=False)
    actor_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    actor_role: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class Shipment(Base):
    __tablename__ = "shipments"
    __table_args__ = (
        # One shipment per order.
        UniqueConstraint("order_id", name="uq_shipments_order_id"),
        CheckConstraint(
            "status IN ('assigned', 'picked_up', 'in_transit', 'delivered', 'cancelled')",
            name="status_allowed",
        ),
        Index("ix_shipments_transporter_id", "transporter_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    order_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("orders.id", ondelete="CASCADE"), nullable=False
    )
    transporter_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    assigned_by: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )

    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="assigned")

    # Phase 32: the vehicle carrying this shipment. Optional — a shipment may have none.
    # The details are **snapshotted** here, not read through the FK, so a completed
    # shipment keeps the registration/type/capacity that actually made the trip even if
    # the vehicle is later renamed, re-typed or paused.
    vehicle_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("vehicles.id", ondelete="SET NULL"), nullable=True
    )
    vehicle_registration_number: Mapped[str | None] = mapped_column(
        String(24), nullable=True
    )
    vehicle_type: Mapped[str | None] = mapped_column(String(24), nullable=True)
    vehicle_capacity_kg: Mapped[Decimal | None] = mapped_column(
        Numeric(14, 3), nullable=True
    )
    vehicle_assigned_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    assigned_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    picked_up_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    in_transit_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ShipmentEvent(Base):
    __tablename__ = "shipment_events"
    __table_args__ = (Index("ix_shipment_events_shipment_id", "shipment_id"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    shipment_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("shipments.id", ondelete="CASCADE"), nullable=False
    )
    from_status: Mapped[str | None] = mapped_column(String(16), nullable=True)
    to_status: Mapped[str] = mapped_column(String(16), nullable=False)
    actor_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    actor_role: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
