"""Create crop_listings

Revision ID: 0002_crop_listings
Revises: 0001_users_and_roles
Create Date: 2026-12-01
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_crop_listings"
down_revision: str | None = "0001_users_and_roles"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "crop_listings",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("farmer_id", sa.BigInteger(), nullable=False),
        sa.Column("crop", sa.String(length=64), nullable=False),
        sa.Column("grade", sa.String(length=1), nullable=False),
        sa.Column("district", sa.String(length=96), nullable=False),
        # Inventory quantities are always kilograms, NUMERIC (never float).
        sa.Column("quantity_kg", sa.Numeric(precision=14, scale=3), nullable=False),
        sa.Column("available_kg", sa.Numeric(precision=14, scale=3), nullable=False),
        sa.Column("input_quantity", sa.Numeric(precision=14, scale=3), nullable=False),
        sa.Column("input_unit", sa.String(length=16), nullable=False),
        # INR per kg.
        sa.Column("price_per_kg", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column("pickup_date", sa.Date(), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="active", nullable=False),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_crop_listings"),
        sa.ForeignKeyConstraint(
            ["farmer_id"],
            ["users.id"],
            name="fk_crop_listings_farmer_id_users",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint("quantity_kg > 0", name="ck_crop_listings_quantity_positive"),
        sa.CheckConstraint("available_kg >= 0", name="ck_crop_listings_available_non_negative"),
        sa.CheckConstraint(
            "available_kg <= quantity_kg", name="ck_crop_listings_available_within_quantity"
        ),
        sa.CheckConstraint("price_per_kg > 0", name="ck_crop_listings_price_positive"),
        sa.CheckConstraint(
            "grade IN ('A', 'B', 'C')", name="ck_crop_listings_grade_allowed"
        ),
        sa.CheckConstraint(
            "status IN ('active', 'closed')", name="ck_crop_listings_status_allowed"
        ),
    )
    op.create_index(
        "ix_crop_listings_search",
        "crop_listings",
        ["status", "crop", "district"],
        unique=False,
    )
    op.create_index("ix_crop_listings_farmer_id", "crop_listings", ["farmer_id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_crop_listings_farmer_id", table_name="crop_listings")
    op.drop_index("ix_crop_listings_search", table_name="crop_listings")
    op.drop_table("crop_listings")
