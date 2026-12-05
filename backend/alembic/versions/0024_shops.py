"""Retailer shops and their farm-tool product catalog

A Retailer owns at most **one shop** (a unique ``owner_id``), described by a name, a district
and an optional description. The shop lists **products**: farm tools for this first version,
each with a name, a price in INR per selling unit, a free-text unit label (``bag``, ``piece``)
and stock counted in **whole selling units**.

Visibility is a product status:

* ``published`` — in the farmer-facing catalog (zero stock still shows, as *Out of stock*);
* ``paused``    — hidden from the catalog, still visible to its owner.

Revision ID: 0024_shops
Revises: 0023_offer_counters
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0024_shops"
down_revision: str | None = "0023_offer_counters"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_PRODUCT_STATUSES = "('published', 'paused')"
_PRODUCT_CATEGORIES = "('farm_tool')"


def upgrade() -> None:
    op.create_table(
        "shops",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "owner_id",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("district", sa.String(length=80), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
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
        sa.CheckConstraint("length(btrim(name)) > 0", name="ck_shops_name_not_blank"),
        sa.CheckConstraint("length(btrim(district)) > 0", name="ck_shops_district_not_blank"),
        # One shop per retailer.
        sa.UniqueConstraint("owner_id", name="uq_shops_one_per_owner"),
    )
    op.create_index("ix_shops_district", "shops", ["district"])

    op.create_table(
        "shop_products",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "shop_id",
            sa.BigInteger(),
            sa.ForeignKey("shops.id", ondelete="CASCADE"),
            nullable=False,
        ),
        # Denormalised so the catalog filter never needs to join the shop.
        sa.Column("district", sa.String(length=80), nullable=False),
        sa.Column("category", sa.String(length=24), nullable=False, server_default="farm_tool"),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("price_per_unit", sa.Numeric(12, 2), nullable=False),
        sa.Column("unit_label", sa.String(length=40), nullable=False),
        # Whole selling units only — an integer, not a fractional quantity.
        sa.Column("stock_units", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "status", sa.String(length=12), nullable=False, server_default=sa.text("'published'")
        ),
        sa.Column("description", sa.Text(), nullable=True),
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
        sa.CheckConstraint("length(btrim(name)) > 0", name="ck_shop_products_name_not_blank"),
        sa.CheckConstraint("length(btrim(unit_label)) > 0", name="ck_shop_products_unit_not_blank"),
        sa.CheckConstraint("price_per_unit > 0", name="ck_shop_products_price_positive"),
        sa.CheckConstraint("stock_units >= 0", name="ck_shop_products_stock_non_negative"),
        sa.CheckConstraint(
            f"status IN {_PRODUCT_STATUSES}", name="ck_shop_products_status_allowed"
        ),
        sa.CheckConstraint(
            f"category IN {_PRODUCT_CATEGORIES}", name="ck_shop_products_category_allowed"
        ),
    )
    op.create_index("ix_shop_products_shop_id", "shop_products", ["shop_id"])
    op.create_index("ix_shop_products_district", "shop_products", ["district"])
    op.create_index(
        "ix_shop_products_catalog",
        "shop_products",
        ["status", "district", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_shop_products_catalog", table_name="shop_products")
    op.drop_index("ix_shop_products_district", table_name="shop_products")
    op.drop_index("ix_shop_products_shop_id", table_name="shop_products")
    op.drop_table("shop_products")
    op.drop_index("ix_shops_district", table_name="shops")
    op.drop_table("shops")
