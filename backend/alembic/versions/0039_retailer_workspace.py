"""Retailer Workspace Phase 1/2: shop profile, batches, allocations, order fulfilment

Everything here is **additive** and safe over the existing pilot data. No column is dropped,
renamed or narrowed; every new column is nullable or has a server default, and existing shop
orders keep their exact meaning.

* ``shops`` — storefront profile: ``address``, ``latitude``/``longitude``, ``contact_phone``,
  ``opening_hours`` (JSONB day map), ``opening_hours_note``, ``verification_status`` (default
  ``unverified``; a CHECK keeps the four states honest), ``payment_mode``/``payment_reference``.
* ``shop_product_batches`` — a dated lot: ``batch_number`` (unique per product),
  ``manufactured_on``, ``expiry_date``, ``received_units`` (what arrived), ``units`` (what is
  still sellable in it). Existing products need no backfill: their stock stays in the
  untracked ``shop_products.stock_units`` pool and remains sellable exactly as before.
* ``shop_orders`` — ``fulfilment`` (``pickup`` default), ``declined_reason``,
  ``payment_instruction``, ``price_revision`` (default 0) and ``inventory_released_at``.
  ``fulfilment`` is **derived from the existing data**, not assumed: an order that was asked
  for delivery (``delivery_status <> 'not_required'``) becomes a delivery order, everything
  else — including every pre-delivery Phase-25 order — stays pickup.
* ``shop_order_allocations`` — which batch each confirmed unit came from (``pool`` rows for
  untracked stock), so cancellation restores stock where it came from.
* ``shop_order_price_revisions`` — append-only history of agreed-quantity/price corrections.

Report indexes: shop-orders by ``(shop_id, created_at)`` and
``(shop_id, status, confirmed_at)`` keep date-filtered sales totals cheap.

Revision ID: 0039_retailer_workspace
Revises: 99fb92c09315
Create Date: 2026-12-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0039_retailer_workspace"
down_revision: str | None = "99fb92c09315"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_VERIFICATION = "('unverified', 'pending', 'verified', 'rejected')"
_PAYMENT_MODES = "('cash', 'upi', 'bank_transfer', 'pay_later')"


def upgrade() -> None:
    # --- shops: storefront profile ------------------------------------------------
    op.add_column("shops", sa.Column("address", sa.String(length=400), nullable=True))
    op.add_column("shops", sa.Column("latitude", sa.Numeric(9, 6), nullable=True))
    op.add_column("shops", sa.Column("longitude", sa.Numeric(9, 6), nullable=True))
    op.add_column("shops", sa.Column("contact_phone", sa.String(length=20), nullable=True))
    op.add_column("shops", sa.Column("opening_hours", JSONB(), nullable=True))
    op.add_column("shops", sa.Column("opening_hours_note", sa.String(length=400), nullable=True))
    op.add_column(
        "shops",
        sa.Column(
            "verification_status",
            sa.String(length=12),
            nullable=False,
            server_default="unverified",
        ),
    )
    op.add_column("shops", sa.Column("payment_mode", sa.String(length=16), nullable=True))
    op.add_column("shops", sa.Column("payment_reference", sa.String(length=120), nullable=True))
    op.create_check_constraint(
        "ck_shops_verification_status_allowed",
        "shops",
        f"verification_status IN {_VERIFICATION}",
    )
    op.create_check_constraint(
        "ck_shops_payment_mode_allowed",
        "shops",
        f"payment_mode IS NULL OR payment_mode IN {_PAYMENT_MODES}",
    )
    # A pin is either complete or absent — never half a coordinate.
    op.create_check_constraint(
        "ck_shops_pin_complete",
        "shops",
        "(latitude IS NULL AND longitude IS NULL) OR (latitude IS NOT NULL AND longitude IS NOT NULL)",
    )
    op.create_check_constraint(
        "ck_shops_latitude_range",
        "shops",
        "latitude IS NULL OR (latitude >= -90 AND latitude <= 90)",
    )
    op.create_check_constraint(
        "ck_shops_longitude_range",
        "shops",
        "longitude IS NULL OR (longitude >= -180 AND longitude <= 180)",
    )

    # --- shop_orders: fulfilment and agreement history ----------------------------
    op.add_column(
        "shop_orders",
        sa.Column("fulfilment", sa.String(length=12), nullable=False, server_default="pickup"),
    )
    op.add_column("shop_orders", sa.Column("declined_reason", sa.String(length=300), nullable=True))
    op.add_column(
        "shop_orders", sa.Column("payment_instruction", sa.String(length=160), nullable=True)
    )
    op.add_column(
        "shop_orders",
        sa.Column("price_revision", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "shop_orders",
        sa.Column("inventory_released_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_check_constraint(
        "ck_shop_orders_fulfilment_allowed",
        "shop_orders",
        "fulfilment IN ('pickup', 'delivery')",
    )
    # Preserve delivery history: an order that asked for delivery was a delivery order.
    op.execute(
        "UPDATE shop_orders SET fulfilment = 'delivery' WHERE delivery_status <> 'not_required'"
    )
    op.create_index("ix_shop_orders_shop_created", "shop_orders", ["shop_id", "created_at"])
    op.create_index(
        "ix_shop_orders_shop_status_confirmed",
        "shop_orders",
        ["shop_id", "status", "confirmed_at"],
    )

    # --- batches ------------------------------------------------------------------
    op.create_table(
        "shop_product_batches",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "product_id",
            sa.BigInteger(),
            sa.ForeignKey("shop_products.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "shop_id",
            sa.BigInteger(),
            sa.ForeignKey("shops.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("batch_number", sa.String(length=60), nullable=False),
        sa.Column("manufactured_on", sa.Date(), nullable=True),
        sa.Column("expiry_date", sa.Date(), nullable=True),
        sa.Column("received_units", sa.Integer(), nullable=False),
        sa.Column("units", sa.Integer(), nullable=False),
        sa.Column("cost_per_unit", sa.Numeric(12, 2), nullable=True),
        sa.Column("received_on", sa.Date(), nullable=False, server_default=sa.func.current_date()),
        sa.Column("note", sa.String(length=300), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint(
            "length(btrim(batch_number)) > 0", name="ck_batches_number_not_blank"
        ),
        sa.CheckConstraint("units >= 0", name="ck_batches_units_non_negative"),
        sa.CheckConstraint("received_units >= 0", name="ck_batches_received_non_negative"),
        sa.CheckConstraint("units <= received_units", name="ck_batches_units_within_received"),
        sa.CheckConstraint(
            "expiry_date IS NULL OR manufactured_on IS NULL OR expiry_date >= manufactured_on",
            name="ck_batches_expiry_after_manufacture",
        ),
        sa.UniqueConstraint(
            "product_id", "batch_number", name="uq_shop_product_batches_product_number"
        ),
    )
    op.create_index("ix_shop_product_batches_product_id", "shop_product_batches", ["product_id"])
    op.create_index("ix_shop_product_batches_shop_id", "shop_product_batches", ["shop_id"])
    op.create_index("ix_shop_product_batches_expiry_date", "shop_product_batches", ["expiry_date"])

    # --- allocations ----------------------------------------------------------------
    op.create_table(
        "shop_order_allocations",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "order_id",
            sa.BigInteger(),
            sa.ForeignKey("shop_orders.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "batch_id",
            sa.BigInteger(),
            sa.ForeignKey("shop_product_batches.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("source", sa.String(length=8), nullable=False, server_default="batch"),
        sa.Column("units", sa.Integer(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint("units > 0", name="ck_allocations_units_positive"),
        sa.CheckConstraint("source IN ('pool', 'batch')", name="ck_allocations_source_allowed"),
        sa.CheckConstraint(
            "(source = 'batch' AND batch_id IS NOT NULL) OR (source = 'pool' AND batch_id IS NULL)",
            name="ck_allocations_source_matches_batch",
        ),
        # One row per batch per order — a batch is touched at most once by a confirmation.
        # NULL ``batch_id`` (the pool rows) are distinct in Postgres, so the app keeps pool to
        # one row per order and the CHECK above keeps a batch row from losing its id.
        sa.UniqueConstraint("order_id", "batch_id", name="uq_allocations_order_batch"),
    )
    op.create_index("ix_shop_order_allocations_order_id", "shop_order_allocations", ["order_id"])
    # At most one pool row per order, enforced by the database rather than by convention.
    op.create_index(
        "uq_allocations_one_pool_per_order",
        "shop_order_allocations",
        ["order_id"],
        unique=True,
        postgresql_where=sa.text("source = 'pool'"),
    )

    # --- price revisions ------------------------------------------------------------
    op.create_table(
        "shop_order_price_revisions",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "order_id",
            sa.BigInteger(),
            sa.ForeignKey("shop_orders.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("quantity_units", sa.Integer(), nullable=False),
        sa.Column("price_per_unit", sa.Numeric(12, 2), nullable=False),
        sa.Column("total_amount", sa.Numeric(14, 2), nullable=False),
        sa.Column(
            "changed_by_id",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("reason", sa.String(length=300), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint("quantity_units > 0", name="ck_price_revisions_quantity_positive"),
        sa.CheckConstraint("price_per_unit > 0", name="ck_price_revisions_price_positive"),
        sa.CheckConstraint("total_amount > 0", name="ck_price_revisions_total_positive"),
        sa.UniqueConstraint("order_id", "revision", name="uq_price_revisions_order_revision"),
    )
    op.create_index(
        "ix_shop_order_price_revisions_order_id", "shop_order_price_revisions", ["order_id"]
    )

    # --- recorded payments ----------------------------------------------------------
    # One row per receipt the shop records against an order. Reports show these separately
    # from order value; nothing is settled or refunded here.
    op.create_table(
        "shop_order_payments",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "order_id",
            sa.BigInteger(),
            sa.ForeignKey("shop_orders.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "shop_id",
            sa.BigInteger(),
            sa.ForeignKey("shops.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("amount", sa.Numeric(14, 2), nullable=False),
        sa.Column("method", sa.String(length=16), nullable=False, server_default="cash"),
        sa.Column("reference", sa.String(length=120), nullable=True),
        sa.Column(
            "received_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "recorded_by_id",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("note", sa.String(length=300), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint("amount > 0", name="ck_order_payments_amount_positive"),
        sa.CheckConstraint(
            "method IN ('cash', 'upi', 'bank_transfer', 'pay_later')",
            name="ck_order_payments_method_allowed",
        ),
    )
    op.create_index("ix_shop_order_payments_order_id", "shop_order_payments", ["order_id"])
    op.create_index("ix_shop_order_payments_shop_id", "shop_order_payments", ["shop_id"])
    op.create_index(
        "ix_shop_order_payments_shop_received",
        "shop_order_payments",
        ["shop_id", "received_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_shop_order_payments_shop_received", table_name="shop_order_payments")
    op.drop_index("ix_shop_order_payments_shop_id", table_name="shop_order_payments")
    op.drop_index("ix_shop_order_payments_order_id", table_name="shop_order_payments")
    op.drop_table("shop_order_payments")

    op.drop_index("ix_shop_order_price_revisions_order_id", table_name="shop_order_price_revisions")
    op.drop_table("shop_order_price_revisions")

    op.drop_index("uq_allocations_one_pool_per_order", table_name="shop_order_allocations")
    op.drop_index("ix_shop_order_allocations_order_id", table_name="shop_order_allocations")
    op.drop_table("shop_order_allocations")

    op.drop_index("ix_shop_product_batches_expiry_date", table_name="shop_product_batches")
    op.drop_index("ix_shop_product_batches_shop_id", table_name="shop_product_batches")
    op.drop_index("ix_shop_product_batches_product_id", table_name="shop_product_batches")
    op.drop_table("shop_product_batches")

    op.drop_index("ix_shop_orders_shop_status_confirmed", table_name="shop_orders")
    op.drop_index("ix_shop_orders_shop_created", table_name="shop_orders")
    op.drop_constraint("ck_shop_orders_fulfilment_allowed", "shop_orders", type_="check")
    op.drop_column("shop_orders", "inventory_released_at")
    op.drop_column("shop_orders", "price_revision")
    op.drop_column("shop_orders", "payment_instruction")
    op.drop_column("shop_orders", "declined_reason")
    op.drop_column("shop_orders", "fulfilment")

    op.drop_constraint("ck_shops_longitude_range", "shops", type_="check")
    op.drop_constraint("ck_shops_latitude_range", "shops", type_="check")
    op.drop_constraint("ck_shops_pin_complete", "shops", type_="check")
    op.drop_constraint("ck_shops_payment_mode_allowed", "shops", type_="check")
    op.drop_constraint("ck_shops_verification_status_allowed", "shops", type_="check")
    op.drop_column("shops", "payment_reference")
    op.drop_column("shops", "payment_mode")
    op.drop_column("shops", "verification_status")
    op.drop_column("shops", "opening_hours_note")
    op.drop_column("shops", "opening_hours")
    op.drop_column("shops", "contact_phone")
    op.drop_column("shops", "longitude")
    op.drop_column("shops", "latitude")
    op.drop_column("shops", "address")
