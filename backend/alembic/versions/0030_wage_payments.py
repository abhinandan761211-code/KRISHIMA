"""Wage payments for approved attendance days

``wage_payments`` records what a job owner actually paid a worker for one approved
workday. Money is ``NUMERIC(12, 2)``, matching the daily rate and other amounts.

``uq_wage_payments_attendance_id`` is the "one payment per attendance day" rule: a second
payment for the same day cannot be inserted at all, so the service can only ever replay
the original or refuse.

Wage *figures* (earned / paid / pending) are derived from approved attendance and these
payments — nothing stores a running balance that could drift.

Revision ID: 0030_wage_payments
Revises: 0029_worker_attendance
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0030_wage_payments"
down_revision: str | None = "0029_worker_attendance"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

MONEY = sa.Numeric(12, 2)


def upgrade() -> None:
    op.create_table(
        "wage_payments",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "attendance_id",
            sa.BigInteger(),
            sa.ForeignKey("worker_attendance.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "job_id",
            sa.BigInteger(),
            sa.ForeignKey("jobs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "worker_id",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("daily_rate", MONEY, nullable=False),
        sa.Column("amount", MONEY, nullable=False),
        sa.Column("method", sa.String(length=16), nullable=False),
        sa.Column("reference", sa.String(length=120), nullable=True),
        sa.Column(
            "recorded_by",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "paid_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint("attendance_id", name="uq_wage_payments_attendance_id"),
        sa.CheckConstraint("amount > 0", name="ck_wage_payments_amount_positive"),
        sa.CheckConstraint(
            "method IN ('cash', 'upi', 'bank_transfer', 'other')",
            name="ck_wage_payments_method_allowed",
        ),
    )
    op.create_index("ix_wage_payments_job_id", "wage_payments", ["job_id"])
    op.create_index("ix_wage_payments_worker_id", "wage_payments", ["worker_id"])


def downgrade() -> None:
    op.drop_index("ix_wage_payments_worker_id", table_name="wage_payments")
    op.drop_index("ix_wage_payments_job_id", table_name="wage_payments")
    op.drop_table("wage_payments")
