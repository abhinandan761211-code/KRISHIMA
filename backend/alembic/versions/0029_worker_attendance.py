"""Worker attendance on hired applications

One row per hired application per workday, with the workday in Asia/Kolkata and the
check-in/check-out instants in UTC.

``uq_worker_attendance_application_workday`` is what enforces "one record per workday" at
the database level, so a duplicate check-in racing a first one cannot create a second row.

Revision ID: 0029_worker_attendance
Revises: 0028_warehouse_stock
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0029_worker_attendance"
down_revision: str | None = "0028_warehouse_stock"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "worker_attendance",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "application_id",
            sa.BigInteger(),
            sa.ForeignKey("job_applications.id", ondelete="CASCADE"),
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
        # Asia/Kolkata calendar date the shift belongs to.
        sa.Column("workday", sa.Date(), nullable=False),
        # UTC instants.
        sa.Column("check_in_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("check_out_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "status", sa.String(length=12), nullable=False, server_default="present"
        ),
        sa.Column(
            "approved_by",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.UniqueConstraint(
            "application_id", "workday", name="uq_worker_attendance_application_workday"
        ),
        sa.CheckConstraint(
            "status IN ('present', 'approved')", name="ck_worker_attendance_status_allowed"
        ),
        sa.CheckConstraint(
            "check_out_at IS NULL OR check_out_at >= check_in_at",
            name="ck_worker_attendance_checkout_after_checkin",
        ),
    )
    op.create_index(
        "ix_worker_attendance_worker_id", "worker_attendance", ["worker_id", "workday"]
    )
    op.create_index(
        "ix_worker_attendance_job_id", "worker_attendance", ["job_id", "workday"]
    )


def downgrade() -> None:
    op.drop_index("ix_worker_attendance_job_id", table_name="worker_attendance")
    op.drop_index("ix_worker_attendance_worker_id", table_name="worker_attendance")
    op.drop_table("worker_attendance")
