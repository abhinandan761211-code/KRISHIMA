"""Shop orders: a farmer buys whole selling units of a shop product for pickup

A shop order is its own table rather than a row in ``orders``: it sells **whole selling units**
of a catalog product at a fixed price, with no crop, grade, shipment or delivery charge. What
it does share with a crop order is the two mechanics that matter:

* **idempotency** — ``(farmer_id, idempotency_key)`` is unique, and NULL keys never collide,
  exactly as ``orders`` does it, so a retried request returns the original order;
* **stock reservation at confirmation**, released once on cancellation.

Statuses::

    requested ──confirm──> confirmed ──collect──> collected
        │                     │
        └──decline──> declined└──cancel──> cancelled

Only ``confirmed`` holds reserved stock. ``requested`` merely promises it is satisfiable, so
the catalog keeps showing the units until the shop owner confirms.

Revision ID: 0025_shop_orders
Revises: 0024_shops
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0025_shop_orders"
down_revision: str | None = "0024_shops"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_STATUSES = "('requested', 'confirmed', 'declined', 'cancelled', 'collected')"


def upgrade() -> None:
    op.create_table(
        "shop_orders",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "product_id",
            sa.BigInteger(),
            sa.ForeignKey("shop_products.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "shop_id",
            sa.BigInteger(),
            sa.ForeignKey("shops.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "retailer_id",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "farmer_id",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        # Everything the order needs is snapshotted: a later edit or rename of the product
        # must not rewrite what was bought.
        sa.Column("product_name", sa.String(length=160), nullable=False),
        sa.Column("unit_label", sa.String(length=40), nullable=False),
        sa.Column("price_per_unit", sa.Numeric(12, 2), nullable=False),
        sa.Column("quantity_units", sa.Integer(), nullable=False),
        sa.Column("total_amount", sa.Numeric(14, 2), nullable=False),
        sa.Column("district", sa.String(length=80), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column(
            "status", sa.String(length=12), nullable=False, server_default=sa.text("'requested'")
        ),
        sa.Column("idempotency_key", sa.String(length=64), nullable=True),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("declined_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_by", sa.String(length=12), nullable=True),
        sa.Column("collected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint("quantity_units > 0", name="ck_shop_orders_quantity_positive"),
        sa.CheckConstraint("price_per_unit > 0", name="ck_shop_orders_price_positive"),
        sa.CheckConstraint("total_amount > 0", name="ck_shop_orders_total_positive"),
        sa.CheckConstraint(f"status IN {_STATUSES}", name="ck_shop_orders_status_allowed"),
        sa.CheckConstraint(
            "cancelled_by IS NULL OR cancelled_by IN ('farmer', 'retailer')",
            name="ck_shop_orders_cancelled_by_allowed",
        ),
    )
    # Same shape as orders: NULL keys are distinct, so key-less clients never collide.
    op.create_unique_constraint(
        "uq_shop_orders_farmer_idempotency_key",
        "shop_orders",
        ["farmer_id", "idempotency_key"],
    )
    op.create_index("ix_shop_orders_farmer_id", "shop_orders", ["farmer_id", "created_at"])
    op.create_index("ix_shop_orders_retailer_id", "shop_orders", ["retailer_id", "created_at"])
    op.create_index("ix_shop_orders_product_id", "shop_orders", ["product_id"])
    op.create_index("ix_shop_orders_status", "shop_orders", ["status"])


def downgrade() -> None:
    op.drop_index("ix_shop_orders_status", table_name="shop_orders")
    op.drop_index("ix_shop_orders_product_id", table_name="shop_orders")
    op.drop_index("ix_shop_orders_retailer_id", table_name="shop_orders")
    op.drop_index("ix_shop_orders_farmer_id", table_name="shop_orders")
    op.drop_constraint("uq_shop_orders_farmer_idempotency_key", "shop_orders", type_="unique")
    op.drop_table("shop_orders")
