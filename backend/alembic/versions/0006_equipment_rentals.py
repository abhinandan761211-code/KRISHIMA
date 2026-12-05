"""Create equipment and equipment_rentals

Revision ID: 0006_equipment_rentals
Revises: 0005_workers_and_jobs
Create Date: 2026-12-01
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006_equipment_rentals"
down_revision: str | None = "0005_workers_and_jobs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "equipment",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("owner_id", sa.BigInteger(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("equipment_type", sa.String(length=24), nullable=False),
        sa.Column("district", sa.String(length=96), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("daily_rate", sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column("status", sa.String(length=8), server_default="active", nullable=False),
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
        sa.PrimaryKeyConstraint("id", name="pk_equipment"),
        sa.ForeignKeyConstraint(
            ["owner_id"], ["users.id"], name="fk_equipment_owner_id_users", ondelete="RESTRICT"
        ),
        sa.CheckConstraint("daily_rate > 0", name="ck_equipment_daily_rate_positive"),
        sa.CheckConstraint(
            "status IN ('active', 'paused')", name="ck_equipment_status_allowed"
        ),
    )
    op.create_index(
        "ix_equipment_search",
        "equipment",
        ["status", "equipment_type", "district"],
        unique=False,
    )
    op.create_index("ix_equipment_owner_id", "equipment", ["owner_id"], unique=False)

    op.create_table(
        "equipment_rentals",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("equipment_id", sa.BigInteger(), nullable=False),
        sa.Column("renter_id", sa.BigInteger(), nullable=False),
        sa.Column("owner_id", sa.BigInteger(), nullable=False),
        sa.Column("equipment_name", sa.String(length=120), nullable=False),
        sa.Column("equipment_type", sa.String(length=24), nullable=False),
        sa.Column("district", sa.String(length=96), nullable=False),
        sa.Column("daily_rate", sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column("total_amount", sa.Numeric(precision=16, scale=2), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="requested", nullable=False),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_by", sa.String(length=8), nullable=True),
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
        sa.PrimaryKeyConstraint("id", name="pk_equipment_rentals"),
        sa.ForeignKeyConstraint(
            ["equipment_id"], ["equipment.id"],
            name="fk_equipment_rentals_equipment_id_equipment",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["renter_id"], ["users.id"], name="fk_equipment_rentals_renter_id_users",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"], ["users.id"], name="fk_equipment_rentals_owner_id_users",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint("daily_rate > 0", name="ck_equipment_rentals_daily_rate_positive"),
        sa.CheckConstraint("total_amount >= 0", name="ck_equipment_rentals_total_non_negative"),
        sa.CheckConstraint(
            "end_date > start_date", name="ck_equipment_rentals_date_range_valid"
        ),
        sa.CheckConstraint(
            "status IN ('requested', 'confirmed', 'cancelled')",
            name="ck_equipment_rentals_status_allowed",
        ),
        sa.CheckConstraint(
            "cancelled_by IS NULL OR cancelled_by IN ('owner', 'renter')",
            name="ck_equipment_rentals_cancelled_by_allowed",
        ),
    )
    op.create_index(
        "ix_rentals_equipment_dates",
        "equipment_rentals",
        ["equipment_id", "status", "start_date", "end_date"],
        unique=False,
    )
    op.create_index("ix_rentals_renter_id", "equipment_rentals", ["renter_id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_rentals_renter_id", table_name="equipment_rentals")
    op.drop_index("ix_rentals_equipment_dates", table_name="equipment_rentals")
    op.drop_table("equipment_rentals")
    op.drop_index("ix_equipment_owner_id", table_name="equipment")
    op.drop_index("ix_equipment_search", table_name="equipment")
    op.drop_table("equipment")
