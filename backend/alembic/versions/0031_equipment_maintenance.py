"""Equipment maintenance blocks

``equipment_maintenance`` blocks dates on a machine for servicing. Dates are half-open
``[start_date, end_date)``, matching rentals, so a block may end the day a rental starts.

A cancelled block is kept with ``status = 'cancelled'`` rather than deleted, so the owner
still has the history, while availability treats only ``scheduled`` as blocking.

``reason`` is an internal note: returned to the owner, never to a renter.

Revision ID: 0031_equipment_maintenance
Revises: 0030_wage_payments
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0031_equipment_maintenance"
down_revision: str | None = "0030_wage_payments"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "equipment_maintenance",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "equipment_id",
            sa.BigInteger(),
            sa.ForeignKey("equipment.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "owner_id",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=False),
        sa.Column(
            "status", sa.String(length=12), nullable=False, server_default="scheduled"
        ),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.CheckConstraint("end_date > start_date", name="ck_equipment_maintenance_range_valid"),
        sa.CheckConstraint(
            "status IN ('scheduled', 'cancelled')",
            name="ck_equipment_maintenance_status_allowed",
        ),
        sa.CheckConstraint(
            "length(btrim(reason)) > 0", name="ck_equipment_maintenance_reason_not_blank"
        ),
    )
    op.create_index(
        "ix_equipment_maintenance_equipment_dates",
        "equipment_maintenance",
        ["equipment_id", "status", "start_date", "end_date"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_equipment_maintenance_equipment_dates", table_name="equipment_maintenance"
    )
    op.drop_table("equipment_maintenance")
