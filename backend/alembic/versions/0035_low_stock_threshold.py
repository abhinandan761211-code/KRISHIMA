"""Low-stock threshold on a shop product

Adds one nullable whole-unit column to ``shop_products``:

* ``low_stock_threshold`` — an optional count of **whole selling units**. A product is
  *low in stock* when its available ``stock_units`` are **at or below** this number, and only
  when it is **published** and a threshold is actually configured (``NULL`` means "no
  threshold", not "zero"). ``0`` is a meaningful value: it flags the product once it has sold
  out, and nothing sooner.

The filter is evaluated at request time against ``stock_units`` (the units still available),
so nothing here goes stale when stock moves. The check keeps the value a non-negative whole
count, like ``stock_units`` itself.

Revision ID: 0035_low_stock_threshold
Revises: 0034_saved_suppliers
Create Date: 2026-12-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0035_low_stock_threshold"
down_revision: str | None = "0034_saved_suppliers"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "shop_products",
        sa.Column("low_stock_threshold", sa.Integer(), nullable=True),
    )
    op.create_check_constraint(
        "ck_shop_products_low_stock_threshold_non_negative",
        "shop_products",
        "low_stock_threshold IS NULL OR low_stock_threshold >= 0",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_shop_products_low_stock_threshold_non_negative",
        "shop_products",
        type_="check",
    )
    op.drop_column("shop_products", "low_stock_threshold")
