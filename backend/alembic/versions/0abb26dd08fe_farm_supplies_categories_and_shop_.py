"""Farm-supplies categories and shop-order delivery

Purely additive, safe over existing data:

* widens the ``shop_products.category`` CHECK to accept ``seeds``, ``fertilizer`` and
  ``crop_protection`` alongside the existing ``farm_tool`` (no rows are rewritten — every
  current row is already ``farm_tool``);
* adds ``shop_orders.delivery_status`` (default ``not_required``, so every existing order
  keeps its pickup meaning) and ``shop_orders.delivered_at``.

Revision ID: 0abb26dd08fe
Revises: e0508e9f3b11
Create Date: 2026-12-04 18:46:41.245440
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0abb26dd08fe"
down_revision: str | None = "e0508e9f3b11"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_CATEGORIES = "('farm_tool')"
_NEW_CATEGORIES = "('seeds', 'fertilizer', 'crop_protection', 'farm_tool')"


def upgrade() -> None:
    op.drop_constraint(
        "ck_shop_products_category_allowed", "shop_products", type_="check"
    )
    op.create_check_constraint(
        "ck_shop_products_category_allowed",
        "shop_products",
        f"category IN {_NEW_CATEGORIES}",
    )

    op.add_column(
        "shop_orders",
        sa.Column(
            "delivery_status", sa.String(length=16), nullable=False, server_default="not_required"
        ),
    )
    op.add_column(
        "shop_orders", sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.create_check_constraint(
        "ck_shop_orders_delivery_status_allowed",
        "shop_orders",
        "delivery_status IN ('not_required', 'pending', 'delivered')",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_shop_orders_delivery_status_allowed", "shop_orders", type_="check"
    )
    op.drop_column("shop_orders", "delivered_at")
    op.drop_column("shop_orders", "delivery_status")

    op.drop_constraint(
        "ck_shop_products_category_allowed", "shop_products", type_="check"
    )
    op.create_check_constraint(
        "ck_shop_products_category_allowed",
        "shop_products",
        f"category IN {_OLD_CATEGORIES}",
    )
