"""Create worker_profiles, jobs, job_applications

Revision ID: 0005_workers_and_jobs
Revises: 0004_warehouses_and_bookings
Create Date: 2026-12-01
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005_workers_and_jobs"
down_revision: str | None = "0004_warehouses_and_bookings"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "worker_profiles",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("display_name", sa.String(length=120), nullable=False),
        sa.Column("district", sa.String(length=96), nullable=False),
        sa.Column("skills", postgresql.ARRAY(sa.String(length=48)), nullable=False),
        sa.Column("expected_daily_rate", sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column("bio", sa.Text(), nullable=True),
        sa.Column("is_available", sa.Boolean(), server_default="true", nullable=False),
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
        sa.PrimaryKeyConstraint("id", name="pk_worker_profiles"),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_worker_profiles_user_id_users",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("user_id", name="uq_worker_profiles_user_id"),
        sa.CheckConstraint("expected_daily_rate > 0", name="ck_worker_profiles_daily_rate_positive"),
        sa.CheckConstraint("cardinality(skills) > 0", name="ck_worker_profiles_skills_not_empty"),
    )
    op.create_index(
        "ix_worker_profiles_district", "worker_profiles", ["district"], unique=False
    )
    op.create_index(
        "ix_worker_profiles_skills",
        "worker_profiles",
        ["skills"],
        unique=False,
        postgresql_using="gin",
    )

    op.create_table(
        "jobs",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("employer_id", sa.BigInteger(), nullable=False),
        sa.Column("title", sa.String(length=140), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("district", sa.String(length=96), nullable=False),
        sa.Column("required_skill", sa.String(length=48), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=False),
        sa.Column("workers_needed", sa.Integer(), nullable=False),
        sa.Column("offered_daily_rate", sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column("status", sa.String(length=8), server_default="open", nullable=False),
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
        sa.PrimaryKeyConstraint("id", name="pk_jobs"),
        sa.ForeignKeyConstraint(
            ["employer_id"], ["users.id"], name="fk_jobs_employer_id_users", ondelete="RESTRICT"
        ),
        sa.CheckConstraint("workers_needed > 0", name="ck_jobs_workers_needed_positive"),
        sa.CheckConstraint("offered_daily_rate > 0", name="ck_jobs_daily_rate_positive"),
        sa.CheckConstraint("end_date > start_date", name="ck_jobs_date_range_valid"),
        sa.CheckConstraint("status IN ('open', 'closed')", name="ck_jobs_status_allowed"),
    )
    op.create_index(
        "ix_jobs_search", "jobs", ["status", "district", "required_skill"], unique=False
    )
    op.create_index("ix_jobs_employer_id", "jobs", ["employer_id"], unique=False)
    op.create_index("ix_jobs_dates", "jobs", ["start_date", "end_date"], unique=False)

    op.create_table(
        "job_applications",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("job_id", sa.BigInteger(), nullable=False),
        sa.Column("worker_id", sa.BigInteger(), nullable=False),
        sa.Column("offered_daily_rate", sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=False),
        sa.Column("job_title", sa.String(length=140), nullable=False),
        sa.Column("district", sa.String(length=96), nullable=False),
        sa.Column("required_skill", sa.String(length=48), nullable=False),
        sa.Column("status", sa.String(length=12), server_default="applied", nullable=False),
        sa.Column("message", sa.Text(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_by", sa.String(length=12), nullable=True),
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
        sa.PrimaryKeyConstraint("id", name="pk_job_applications"),
        sa.ForeignKeyConstraint(
            ["job_id"], ["jobs.id"], name="fk_job_applications_job_id_jobs", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["worker_id"], ["users.id"], name="fk_job_applications_worker_id_users",
            ondelete="RESTRICT",
        ),
        # One application per worker per job, enforced by the database.
        sa.UniqueConstraint("job_id", "worker_id", name="uq_job_applications_job_id_worker_id"),
        sa.CheckConstraint(
            "status IN ('applied', 'hired', 'rejected', 'withdrawn')",
            name="ck_job_applications_status_allowed",
        ),
        sa.CheckConstraint(
            "cancelled_by IS NULL OR cancelled_by IN ('employer', 'worker')",
            name="ck_job_applications_cancelled_by_allowed",
        ),
    )
    op.create_index("ix_applications_worker_id", "job_applications", ["worker_id"], unique=False)
    op.create_index(
        "ix_applications_job_status", "job_applications", ["job_id", "status"], unique=False
    )
    op.create_index(
        "ix_applications_worker_status", "job_applications", ["worker_id", "status"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_applications_worker_status", table_name="job_applications")
    op.drop_index("ix_applications_job_status", table_name="job_applications")
    op.drop_index("ix_applications_worker_id", table_name="job_applications")
    op.drop_table("job_applications")
    op.drop_index("ix_jobs_dates", table_name="jobs")
    op.drop_index("ix_jobs_employer_id", table_name="jobs")
    op.drop_index("ix_jobs_search", table_name="jobs")
    op.drop_table("jobs")
    op.drop_index("ix_worker_profiles_skills", table_name="worker_profiles")
    op.drop_index("ix_worker_profiles_district", table_name="worker_profiles")
    op.drop_table("worker_profiles")
