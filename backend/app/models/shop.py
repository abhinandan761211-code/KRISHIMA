"""Retailer shops, their catalog, stock batches and shop orders.

Phase 24 introduced one shop per retailer and its farm-tool products. Phase 25 added shop
orders (request → confirm → collect) with idempotent requests and stock reserved exactly
once at confirmation. The Retailer Workspace (this revision) adds, all without rewriting
existing rows:

* a storefront **profile** on ``shops`` (address, pin, phone, opening hours, verification
  state, published payment instruction);
* **batches** on a product (batch number, manufacture/expiry dates, units left), and the rule
  that sellable stock = untracked ``stock_units`` + non-expired batch units;
* per-order **allocations** recording which batch each unit came from;
* the order's **fulfilment** method, decline reason, payment instruction and a
  ``price_revision`` counter with an append-only ``shop_order_price_revisions`` table.

An order's product fields remain snapshots (Phase 25): correcting an order's price writes a
new revision row and updates that order only — it never touches the product's price or any
other order.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class Shop(Base):
    """A retailer's shop: name, district, description, and the storefront profile.

    The profile columns added for the Retailer Workspace are all nullable, so a shop created
    before they existed (or by a client that does not know them) stays valid. Only ``name``
    and ``district`` are required — the same rule as Phase 24.

    ``opening_hours`` is a JSON map of day → ``{"closed": true}`` or
    ``{"open": "09:00", "close": "18:00"}``. Partial weeks are valid; a missing day means
    "not published", which the UI shows as *Hours not listed*.
    """

    __tablename__ = "shops"
    __table_args__ = (
        UniqueConstraint("owner_id", name="uq_shops_one_per_owner"),
        CheckConstraint("length(btrim(name)) > 0", name="ck_shops_name_not_blank"),
        CheckConstraint("length(btrim(district)) > 0", name="ck_shops_district_not_blank"),
        CheckConstraint(
            "verification_status IN ('unverified', 'pending', 'verified', 'rejected')",
            name="ck_shops_verification_status_allowed",
        ),
        CheckConstraint(
            "payment_mode IS NULL OR payment_mode IN ('cash', 'upi', 'bank_transfer', 'pay_later')",
            name="ck_shops_payment_mode_allowed",
        ),
        # A map pin is complete or absent, and inside valid coordinates.
        CheckConstraint(
            "(latitude IS NULL AND longitude IS NULL) "
            "OR (latitude IS NOT NULL AND longitude IS NOT NULL)",
            name="ck_shops_pin_complete",
        ),
        CheckConstraint(
            "latitude IS NULL OR (latitude >= -90 AND latitude <= 90)",
            name="ck_shops_latitude_range",
        ),
        CheckConstraint(
            "longitude IS NULL OR (longitude >= -180 AND longitude <= 180)",
            name="ck_shops_longitude_range",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    owner_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    # Normalised like every other district in the app (lower-case, single spaces).
    district: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    # --- storefront profile (Retailer Workspace) ---------------------------------
    # Free-text street address and an optional map pin. ``district`` stays the filterable
    # location; these are for the farmer-facing shop page.
    address: Mapped[str | None] = mapped_column(String(400), nullable=True)
    latitude: Mapped[Decimal | None] = mapped_column(Numeric(9, 6), nullable=True)
    longitude: Mapped[Decimal | None] = mapped_column(Numeric(9, 6), nullable=True)
    contact_phone: Mapped[str | None] = mapped_column(String(20), nullable=True)
    opening_hours: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    opening_hours_note: Mapped[str | None] = mapped_column(String(400), nullable=True)
    # Onboarding state. Phase 1 never leaves ``unverified``; the check keeps the column honest.
    verification_status: Mapped[str] = mapped_column(
        String(12), nullable=False, server_default="unverified"
    )
    # How the shop takes payment, published for the farmer. Recorded, never processed here.
    payment_mode: Mapped[str | None] = mapped_column(String(16), nullable=True)
    payment_reference: Mapped[str | None] = mapped_column(String(120), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    products: Mapped[list[ShopProduct]] = relationship(
        back_populates="shop", cascade="all, delete-orphan"
    )


class ShopProduct(Base):
    """One sellable item in a shop.

    ``status`` is the whole visibility rule: ``published`` appears in the farmer-facing catalog
    (even at zero stock, shown as *Out of stock*), ``paused`` is hidden from it but stays
    visible to the owner.
    """

    __tablename__ = "shop_products"
    __table_args__ = (
        CheckConstraint("length(btrim(name)) > 0", name="ck_shop_products_name_not_blank"),
        CheckConstraint(
            "length(btrim(unit_label)) > 0", name="ck_shop_products_unit_not_blank"
        ),
        CheckConstraint("price_per_unit > 0", name="ck_shop_products_price_positive"),
        CheckConstraint("stock_units >= 0", name="ck_shop_products_stock_non_negative"),
        CheckConstraint(
            "low_stock_threshold IS NULL OR low_stock_threshold >= 0",
            name="ck_shop_products_low_stock_threshold_non_negative",
        ),
        CheckConstraint(
            "status IN ('published', 'paused')", name="ck_shop_products_status_allowed"
        ),
        CheckConstraint("category IN ('farm_tool')", name="ck_shop_products_category_allowed"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    shop_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("shops.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # Copied from the shop so the catalog can filter by district without a join.
    district: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    category: Mapped[str] = mapped_column(String(24), nullable=False, server_default="farm_tool")
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    price_per_unit: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    unit_label: Mapped[str] = mapped_column(String(40), nullable=False)
    stock_units: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    # Optional whole-unit alert level. ``NULL`` means "no threshold" — distinct from 0, which
    # flags a published product once its available units reach zero and not sooner.
    low_stock_threshold: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(
        String(12), nullable=False, server_default="published"
    )
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    shop: Mapped[Shop] = relationship(back_populates="products")


class ShopOrder(Base):
    """A farmer's order for whole selling units of one catalog product, for shop pickup.

    Everything about the purchase is snapshotted on the row (name, unit, price, quantity,
    total), so editing or renaming the product later never rewrites what was bought. The
    ``(farmer_id, idempotency_key)`` pair is unique, which is what makes a retried request
    return the original order instead of creating a second one.
    """

    __tablename__ = "shop_orders"
    __table_args__ = (
        UniqueConstraint(
            "farmer_id", "idempotency_key", name="uq_shop_orders_farmer_idempotency_key"
        ),
        CheckConstraint("quantity_units > 0", name="ck_shop_orders_quantity_positive"),
        CheckConstraint("price_per_unit > 0", name="ck_shop_orders_price_positive"),
        CheckConstraint("total_amount > 0", name="ck_shop_orders_total_positive"),
        CheckConstraint(
            "status IN ('requested', 'confirmed', 'declined', 'cancelled', 'collected')",
            name="ck_shop_orders_status_allowed",
        ),
        CheckConstraint(
            "cancelled_by IS NULL OR cancelled_by IN ('farmer', 'retailer')",
            name="ck_shop_orders_cancelled_by_allowed",
        ),
        # Fulfilment/delivery of a confirmed order, independent of the order's own status.
        CheckConstraint(
            "delivery_status IN ('not_required', 'pending', 'delivered')",
            name="ck_shop_orders_delivery_status_allowed",
        ),
        CheckConstraint(
            "fulfilment IN ('pickup', 'delivery')", name="ck_shop_orders_fulfilment_allowed"
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    # RESTRICT: a product with orders must not vanish out from under them.
    product_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("shop_products.id", ondelete="RESTRICT"), nullable=False
    )
    shop_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("shops.id", ondelete="RESTRICT"), nullable=False
    )
    # Denormalised from the shop so "my orders" for a retailer needs no join.
    retailer_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    farmer_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    product_name: Mapped[str] = mapped_column(String(160), nullable=False)
    unit_label: Mapped[str] = mapped_column(String(40), nullable=False)
    price_per_unit: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    quantity_units: Mapped[int] = mapped_column(Integer, nullable=False)
    total_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    district: Mapped[str] = mapped_column(String(80), nullable=False)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(
        String(12), nullable=False, server_default="requested"
    )
    idempotency_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    declined_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_by: Mapped[str | None] = mapped_column(String(12), nullable=True)
    collected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Delivery state of the goods. Shop orders default to pickup (``not_required``); a farmer
    # who asked for delivery moves a confirmed order to ``pending`` until the shop marks it
    # ``delivered``. Kept separate from ``status`` so pickup/collection semantics are unchanged.
    delivery_status: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default="not_required"
    )
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
    # Declined with a reason the farmer can act on ("only 2 left", "closed this week").
    declined_reason: Mapped[str | None] = mapped_column(String(300), nullable=True)
    # How the order reaches the farmer, decided by the request and fixed thereafter. Every
    # order created before this column existed is a pickup order, which is the server default
    # and is also derived from ``delivery_status`` by the migration (see 0039).
    fulfilment: Mapped[str] = mapped_column(
        String(12), nullable=False, server_default="pickup"
    )
    # What the shop published when the buyer ordered (e.g. "cash", "upi:shop@bank"). Shown to
    # both sides; the platform moves no money.
    payment_instruction: Mapped[str | None] = mapped_column(String(160), nullable=True)
    # Bumped each time the owner corrected the agreed quantity/price/note. 0 = never edited.
    price_revision: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    inventory_released_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class ShopProductBatch(Base):
    """A dated lot of a product: batch number, manufacture date, expiry, units left.

    ``units`` is what is *sellable* in this batch right now. It only ever goes down, by
    allocation at confirmation and back up on cancellation — never by the owner editing
    ``stock_units``. An expired batch keeps its units (it is still physical stock on the
    shelf) but no query counts them as sellable.
    """

    __tablename__ = "shop_product_batches"
    __table_args__ = (
        CheckConstraint("length(btrim(batch_number)) > 0", name="ck_batches_number_not_blank"),
        CheckConstraint("units >= 0", name="ck_batches_units_non_negative"),
        CheckConstraint("received_units >= 0", name="ck_batches_received_non_negative"),
        CheckConstraint("units <= received_units", name="ck_batches_units_within_received"),
        CheckConstraint(
            "expiry_date IS NULL OR manufactured_on IS NULL OR expiry_date >= manufactured_on",
            name="ck_batches_expiry_after_manufacture",
        ),
        UniqueConstraint(
            "product_id", "batch_number", name="uq_shop_product_batches_product_number"
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    product_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("shop_products.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # Copied from the product for shop-scoped report queries without a join.
    shop_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("shops.id", ondelete="CASCADE"), nullable=False, index=True
    )
    batch_number: Mapped[str] = mapped_column(String(60), nullable=False)
    manufactured_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    expiry_date: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    received_units: Mapped[int] = mapped_column(Integer, nullable=False)
    units: Mapped[int] = mapped_column(Integer, nullable=False)
    # Optional purchase/cost ledger for the shop's own bookkeeping. Not exposed as a price.
    cost_per_unit: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    received_on: Mapped[date] = mapped_column(
        Date, nullable=False, server_default=func.current_date()
    )
    note: Mapped[str | None] = mapped_column(String(300), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class ShopOrderAllocation(Base):
    """Units an order took from one batch, so cancellation can give them back.

    ``batch_id`` is nullable on purpose: a confirmation that fell back to the product's
    untracked ``stock_units`` pool allocates from the pool, and cancelling must return the
    units to the same place. The unique key ``(order_id, batch_id)`` allows several batch rows
    per order; Postgres treats NULLs as distinct, so "one pool row per order" is additionally
    enforced by the partial unique index ``uq_allocations_one_pool_per_order`` in migration
    0039.
    """

    __tablename__ = "shop_order_allocations"
    __table_args__ = (
        CheckConstraint("units > 0", name="ck_allocations_units_positive"),
        CheckConstraint(
            "source IN ('pool', 'batch')", name="ck_allocations_source_allowed"
        ),
        CheckConstraint(
            "(source = 'batch' AND batch_id IS NOT NULL) OR (source = 'pool' AND batch_id IS NULL)",
            name="ck_allocations_source_matches_batch",
        ),
        UniqueConstraint("order_id", "batch_id", name="uq_allocations_order_batch"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    order_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("shop_orders.id", ondelete="CASCADE"), nullable=False, index=True
    )
    batch_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("shop_product_batches.id", ondelete="RESTRICT"), nullable=True
    )
    source: Mapped[str] = mapped_column(String(8), nullable=False, server_default="batch")
    units: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ShopOrderPriceRevision(Base):
    """Append-only record of an agreed-quantity/price correction by the shop owner.

    The order row always holds the *current* agreement. A revision row holds what was agreed
    before, so a farmer can always see what the shop changed and when. It also carries the
    pre-revision total as a second proof that history was not rewritten.
    """

    __tablename__ = "shop_order_price_revisions"
    __table_args__ = (
        CheckConstraint("quantity_units > 0", name="ck_price_revisions_quantity_positive"),
        CheckConstraint("price_per_unit > 0", name="ck_price_revisions_price_positive"),
        CheckConstraint("total_amount > 0", name="ck_price_revisions_total_positive"),
        UniqueConstraint("order_id", "revision", name="uq_price_revisions_order_revision"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    order_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("shop_orders.id", ondelete="CASCADE"), nullable=False, index=True
    )
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    # The agreement that this revision replaces.
    quantity_units: Mapped[int] = mapped_column(Integer, nullable=False)
    price_per_unit: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    total_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    changed_by_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    reason: Mapped[str | None] = mapped_column(String(300), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ShopOrderPayment(Base):
    """A payment the shop **recorded** against an order. Not a settlement, not a refund.

    The platform moves no money in this phase. This row is the shop's own receipt: how much
    arrived, in what mode, and with what reference. It exists so reports can show *recorded
    payments* as a separate number from *order value* — the two are never added together,
    because an unpaid confirmed order is real revenue owed and a payment is cash in hand.

    Partial payments are allowed (several rows per order); the report sums them. Settlement,
    reconciliation and refunds are a later phase and deliberately have no columns here.
    """

    __tablename__ = "shop_order_payments"
    __table_args__ = (
        CheckConstraint("amount > 0", name="ck_order_payments_amount_positive"),
        CheckConstraint(
            "method IN ('cash', 'upi', 'bank_transfer', 'pay_later')",
            name="ck_order_payments_method_allowed",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    order_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("shop_orders.id", ondelete="CASCADE"), nullable=False, index=True
    )
    shop_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("shops.id", ondelete="CASCADE"), nullable=False, index=True
    )
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    method: Mapped[str] = mapped_column(String(16), nullable=False, server_default="cash")
    reference: Mapped[str | None] = mapped_column(String(120), nullable=True)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    recorded_by_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    note: Mapped[str | None] = mapped_column(String(300), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
