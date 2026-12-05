"""Farmer workspace: farms and crop cycles

Adds the two records behind the Farmer dashboard's **My Farms** and **My Crops**:

* ``farms`` — the farmer's land: name, village, district, area in acres or hectares, plus
  the canonical ``area_acres`` used for every comparison.
* ``crop_cycles`` — one crop, one season under a farm: crop, variety, sowing date,
  expected and actual harvest dates, and ``planned`` / ``growing`` / ``harvested``,
  with the acreage it occupies so a farm cannot be over-committed.

Both are private to their ``farmer_id`` and cascade on account deletion. No existing
table changes; both start empty.

Revision ID: 0014_farms_crops
Revises: 0013_post_moderation
Create Date: 2026-12-02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0014_farms_crops"
down_revision: str | None = "0013_post_moderation"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "farms",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("farmer_id", sa.BigInteger(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("village", sa.String(length=120), nullable=False),
        sa.Column("district", sa.String(length=96), nullable=False),
        sa.Column("area", sa.Numeric(12, 3), nullable=False),
        sa.Column("area_unit", sa.String(length=12), nullable=False),
        sa.Column("area_acres", sa.Numeric(14, 4), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name="pk_farms"),
        sa.ForeignKeyConstraint(
            ["farmer_id"], ["users.id"], name="fk_farms_farmer_id_users", ondelete="CASCADE"
        ),
        sa.UniqueConstraint("farmer_id", "name", name="uq_farms_farmer_name"),
        sa.CheckConstraint("area > 0", name="ck_farms_area_positive"),
        sa.CheckConstraint(
            "area_unit IN ('acres', 'hectares')", name="ck_farms_area_unit_allowed"
        ),
        sa.CheckConstraint("area_acres > 0", name="ck_farms_area_acres_positive"),
    )
    op.create_index("ix_farms_farmer_id", "farms", ["farmer_id"], unique=False)

    op.create_table(
        "crop_cycles",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("farm_id", sa.BigInteger(), nullable=False),
        sa.Column("farmer_id", sa.BigInteger(), nullable=False),
        sa.Column("crop", sa.String(length=64), nullable=False),
        sa.Column("variety", sa.String(length=120), nullable=True),
        sa.Column("sowing_date", sa.Date(), nullable=False),
        sa.Column("expected_harvest_date", sa.Date(), nullable=True),
        sa.Column("actual_harvest_date", sa.Date(), nullable=True),
        sa.Column("area", sa.Numeric(12, 3), nullable=False),
        sa.Column("area_acres", sa.Numeric(14, 4), nullable=False),
        sa.Column("status", sa.String(length=12), server_default="planned", nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name="pk_crop_cycles"),
        sa.ForeignKeyConstraint(
            ["farm_id"], ["farms.id"], name="fk_crop_cycles_farm_id_farms", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["farmer_id"], ["users.id"], name="fk_crop_cycles_farmer_id_users", ondelete="CASCADE"
        ),
        sa.CheckConstraint(
            "status IN ('planned', 'growing', 'harvested')", name="ck_crop_cycles_status_allowed"
        ),
        sa.CheckConstraint("area > 0", name="ck_crop_cycles_area_positive"),
        sa.CheckConstraint("area_acres > 0", name="ck_crop_cycles_area_acres_positive"),
        sa.CheckConstraint(
            "expected_harvest_date IS NULL OR expected_harvest_date >= sowing_date",
            name="ck_crop_cycles_expected_after_sowing",
        ),
        sa.CheckConstraint(
            "actual_harvest_date IS NULL OR actual_harvest_date >= sowing_date",
            name="ck_crop_cycles_actual_after_sowing",
        ),
        sa.CheckConstraint(
            "status <> 'harvested' OR actual_harvest_date IS NOT NULL",
            name="ck_crop_cycles_harvested_requires_actual_date",
        ),
        sa.CheckConstraint(
            "status = 'harvested' OR actual_harvest_date IS NULL",
            name="ck_crop_cycles_actual_date_only_when_harvested",
        ),
    )
    op.create_index("ix_crop_cycles_farm_id", "crop_cycles", ["farm_id"], unique=False)
    op.create_index("ix_crop_cycles_farmer_id", "crop_cycles", ["farmer_id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_crop_cycles_farmer_id", table_name="crop_cycles")
    op.drop_index("ix_crop_cycles_farm_id", table_name="crop_cycles")
    op.drop_table("crop_cycles")
    op.drop_index("ix_farms_farmer_id", table_name="farms")
    op.drop_table("farms")
