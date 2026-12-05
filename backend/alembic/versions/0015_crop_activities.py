"""Crop calendar and farm activities

Adds ``crop_activities``: one scheduled farm task per row, attached to a crop cycle (and
denormalised to its farm and farmer so calendar filters and ownership checks are a single
indexed predicate).

* ``activity_type`` — ``sowing``, ``irrigation``, ``fertilization``, ``harvesting``,
  ``other``.
* ``status`` — ``planned`` -> ``completed`` (actual date + completion note) or
  ``planned`` -> ``cancelled``. A completed row always carries its actual date and the
  instant it was completed, enforced by CHECK constraints; a cancelled row carries when.
* ``planned_date`` is date-only; the calendar buckets (today/overdue/upcoming) are
  computed against the **India calendar date** in the service, so the database stays
  UTC-only.

No existing table changes; the table starts empty. Rows are deleted with their crop
cycle (``ON DELETE CASCADE``).

Revision ID: 0015_crop_activities
Revises: 0014_farms_crops
Create Date: 2026-12-02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0015_crop_activities"
down_revision: str | None = "0014_farms_crops"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "crop_activities",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("cycle_id", sa.BigInteger(), nullable=False),
        sa.Column("farm_id", sa.BigInteger(), nullable=False),
        sa.Column("farmer_id", sa.BigInteger(), nullable=False),
        sa.Column("activity_type", sa.String(length=16), nullable=False),
        sa.Column("planned_date", sa.Date(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=12), server_default="planned", nullable=False),
        sa.Column("actual_date", sa.Date(), nullable=True),
        sa.Column("completion_note", sa.Text(), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name="pk_crop_activities"),
        sa.ForeignKeyConstraint(
            ["cycle_id"],
            ["crop_cycles.id"],
            name="fk_crop_activities_cycle_id_crop_cycles",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["farm_id"], ["farms.id"], name="fk_crop_activities_farm_id_farms", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["farmer_id"],
            ["users.id"],
            name="fk_crop_activities_farmer_id_users",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "activity_type IN ('sowing', 'irrigation', 'fertilization', 'harvesting', 'other')",
            name="ck_crop_activities_type_allowed",
        ),
        sa.CheckConstraint(
            "status IN ('planned', 'completed', 'cancelled')",
            name="ck_crop_activities_status_allowed",
        ),
        sa.CheckConstraint(
            "status <> 'completed' OR (actual_date IS NOT NULL AND completed_at IS NOT NULL)",
            name="ck_crop_activities_completed_requires_actual_date",
        ),
        sa.CheckConstraint(
            "status = 'completed' OR actual_date IS NULL",
            name="ck_crop_activities_actual_date_only_when_completed",
        ),
        sa.CheckConstraint(
            "status <> 'cancelled' OR cancelled_at IS NOT NULL",
            name="ck_crop_activities_cancelled_requires_timestamp",
        ),
    )
    op.create_index(
        "ix_crop_activities_cycle_id",
        "crop_activities",
        ["cycle_id", "planned_date"],
        unique=False,
    )
    op.create_index(
        "ix_crop_activities_farmer_id",
        "crop_activities",
        ["farmer_id", "planned_date"],
        unique=False,
    )
    op.create_index(
        "ix_crop_activities_farm_id",
        "crop_activities",
        ["farm_id", "planned_date"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_crop_activities_farm_id", table_name="crop_activities")
    op.drop_index("ix_crop_activities_farmer_id", table_name="crop_activities")
    op.drop_index("ix_crop_activities_cycle_id", table_name="crop_activities")
    op.drop_table("crop_activities")
