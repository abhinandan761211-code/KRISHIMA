"""Worker Account: invitations, availability, hourly wages, experience, and worker support cases

Everything here is **additive and safe** over the existing pilot data. No column is dropped or
narrowed; new columns are nullable or carry a server default, and every existing application,
attendance day, wage payment and hire keeps its exact meaning.

* ``worker_profiles.experience_years`` — optional integer; existing profiles stay valid (NULL).
* ``job_applications`` — an invitation reuses this table so a worker can never be *hired* twice
  for one job (the existing capacity/overlap checks run on it unchanged):
  - ``source`` (``application`` default / ``invitation``);
  - new status ``invited`` (pending invitation), distinct from ``applied``;
  - ``rate_unit`` (``daily`` default / ``hourly``) and ``agreed_rate`` — the rate agreed on the
    assignment. Existing rows backfill ``agreed_rate`` from ``offered_daily_rate`` so a job that
    predates the change keeps its exact terms;
  - ``invited_by`` (nullable FK to users) — who sent the invitation.
  The blanket ``uq (job_id, worker_id)`` becomes a **partial unique index over active statuses**
  (``applied``/``invited``/``hired``): a worker may re-apply after withdrawing or being rejected,
  but can never hold two live applications/invitations on the same job.
* ``worker_availability_blocks`` — an unavailability window ``[start_date, end_date)``. A worker
  with no blocks is bookable on any date (unchanged behaviour); a block prevents a hire that
  overlaps it.
* ``wage_payments`` — ``rate_unit`` and ``hours_worked`` (nullable) so an hourly day persists the
  unit and the rounded hours alongside the amount. Existing daily payments read as
  ``rate_unit='daily'`` and ``hours_worked=NULL``.
* ``worker_cases`` + ``worker_case_messages`` — a worker's complaint/grievance tied to one of their
  own assignments, private to the worker and support staff. Append-only messages.
* notifications ``kind`` gains ``job_invitation``, ``invitation_decided``, ``attendance_approved``,
  ``wage_paid`` and ``worker_case_reply``.

Revision ID: 0040_worker_account
Revises: 0039_retailer_workspace
Create Date: 2026-12-05
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0040_worker_account"
down_revision: str | None = "0039_retailer_workspace"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_KINDS_BEFORE = (
    "'order_requested', 'order_confirmed', 'order_cancelled', "
    "'order_completed', 'shipment_assigned', 'shipment_status', "
    "'pickup_details', 'receipt_confirmed', 'issue_reported', "
    "'issue_responded', 'issue_closed', 'payment_submitted', 'payment_confirmed', "
    "'quote_received', 'quote_accepted', 'quote_declined', 'delivery_proof', "
    "'post_hidden', 'post_restored', 'low_stock'"
)
_KINDS_AFTER = _KINDS_BEFORE + (
    ", 'job_invitation', 'invitation_decided', 'attendance_approved', 'wage_paid', "
    "'worker_case_reply'"
)

_ACTIVE_STATUSES = "('applied', 'invited', 'hired')"


def upgrade() -> None:
    # --- worker profile: optional experience -----------------------------------------
    op.add_column(
        "worker_profiles", sa.Column("experience_years", sa.Integer(), nullable=True)
    )
    op.create_check_constraint(
        "experience_years",
        "worker_profiles",
        "experience_years IS NULL OR experience_years BETWEEN 0 AND 70",
    )

    # --- job applications: invitations + agreed rate/unit ----------------------------
    op.add_column(
        "job_applications",
        sa.Column("source", sa.String(length=12), nullable=False, server_default="application"),
    )
    op.add_column(
        "job_applications",
        sa.Column("rate_unit", sa.String(length=8), nullable=False, server_default="daily"),
    )
    op.add_column("job_applications", sa.Column("agreed_rate", sa.Numeric(10, 2), nullable=True))
    op.add_column("job_applications", sa.Column("invited_by", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        "fk_job_applications_invited_by_users",
        "job_applications",
        "users",
        ["invited_by"],
        ["id"],
        ondelete="SET NULL",
    )
    # Backfill the agreed rate from the terms already snapshotted on the row.
    op.execute("UPDATE job_applications SET agreed_rate = offered_daily_rate")
    op.alter_column("job_applications", "agreed_rate", nullable=False)

    # Status set gains 'invited'. Raw DDL keeps the historical constraint name (which the
    # naming convention doubled when the table was created).
    op.execute(
        "ALTER TABLE job_applications DROP CONSTRAINT "
        "ck_job_applications_ck_job_applications_status_allowed"
    )
    op.execute(
        "ALTER TABLE job_applications ADD CONSTRAINT "
        "ck_job_applications_ck_job_applications_status_allowed "
        "CHECK (status IN ('applied', 'invited', 'hired', 'rejected', 'withdrawn'))"
    )
    op.create_check_constraint(
        "source_allowed",
        "job_applications",
        "source IN ('application', 'invitation')",
    )
    op.create_check_constraint(
        "rate_unit_allowed",
        "job_applications",
        "rate_unit IN ('daily', 'hourly')",
    )

    # Replace the blanket unique with a partial unique over active rows.
    op.drop_constraint(
        "uq_job_applications_job_id_worker_id", "job_applications", type_="unique"
    )
    op.create_index(
        "uq_job_applications_active",
        "job_applications",
        ["job_id", "worker_id"],
        unique=True,
        postgresql_where=sa.text(f"status IN {_ACTIVE_STATUSES}"),
    )
    op.create_index(
        "ix_job_applications_worker_source", "job_applications", ["worker_id", "source", "status"]
    )

    # --- availability blocks ---------------------------------------------------------
    op.create_table(
        "worker_availability_blocks",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "worker_id",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=False),
        sa.Column("reason", sa.String(length=200), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint("end_date > start_date", name="ck_worker_availability_range_valid"),
        sa.UniqueConstraint(
            "worker_id", "start_date", "end_date", name="uq_worker_availability_window"
        ),
    )
    op.create_index(
        "ix_worker_availability_worker", "worker_availability_blocks", ["worker_id", "start_date"]
    )

    # --- wages: unit + hours ---------------------------------------------------------
    op.add_column(
        "wage_payments",
        sa.Column("rate_unit", sa.String(length=8), nullable=False, server_default="daily"),
    )
    op.add_column("wage_payments", sa.Column("hours_worked", sa.Numeric(6, 2), nullable=True))
    op.create_check_constraint(
        "rate_unit_allowed",
        "wage_payments",
        "rate_unit IN ('daily', 'hourly')",
    )

    # --- worker support cases --------------------------------------------------------
    op.create_table(
        "worker_cases",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "worker_id",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "application_id",
            sa.BigInteger(),
            sa.ForeignKey("job_applications.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "job_id", sa.BigInteger(), sa.ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("category", sa.String(length=24), nullable=False),
        sa.Column("subject", sa.String(length=140), nullable=False),
        sa.Column("status", sa.String(length=12), nullable=False, server_default="open"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint(
            "category IN ('wage', 'attendance', 'workplace', 'other')",
            name="ck_worker_cases_category_allowed",
        ),
        sa.CheckConstraint(
            "status IN ('open', 'resolved', 'closed')", name="ck_worker_cases_status_allowed"
        ),
    )
    op.create_index("ix_worker_cases_worker", "worker_cases", ["worker_id", "status"])
    op.create_index("ix_worker_cases_status", "worker_cases", ["status", "created_at"])

    op.create_table(
        "worker_case_messages",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "case_id",
            sa.BigInteger(),
            sa.ForeignKey("worker_cases.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "author_id",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("author_role", sa.String(length=12), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint(
            "author_role IN ('worker', 'support')",
            name="ck_worker_case_messages_author_role_allowed",
        ),
    )
    op.create_index("ix_worker_case_messages_case", "worker_case_messages", ["case_id", "id"])

    # --- notifications: new kinds ----------------------------------------------------
    op.execute("ALTER TABLE notifications DROP CONSTRAINT ck_notifications_kind_allowed")
    op.execute(
        "ALTER TABLE notifications ADD CONSTRAINT ck_notifications_kind_allowed "
        f"CHECK (kind IN ({_KINDS_AFTER}))"
    )


def downgrade() -> None:
    # Notifications of the new kinds must go before the narrower CHECK is restored.
    for kind in (
        "job_invitation",
        "invitation_decided",
        "attendance_approved",
        "wage_paid",
        "worker_case_reply",
    ):
        op.execute(f"DELETE FROM notifications WHERE kind = '{kind}'")
    op.execute("ALTER TABLE notifications DROP CONSTRAINT ck_notifications_kind_allowed")
    op.execute(
        "ALTER TABLE notifications ADD CONSTRAINT ck_notifications_kind_allowed "
        f"CHECK (kind IN ({_KINDS_BEFORE}))"
    )

    op.drop_index("ix_worker_case_messages_case", table_name="worker_case_messages")
    op.drop_table("worker_case_messages")
    op.drop_index("ix_worker_cases_status", table_name="worker_cases")
    op.drop_index("ix_worker_cases_worker", table_name="worker_cases")
    op.drop_table("worker_cases")

    op.drop_constraint("rate_unit_allowed", "wage_payments", type_="check")
    op.drop_column("wage_payments", "hours_worked")
    op.drop_column("wage_payments", "rate_unit")

    op.drop_index("ix_worker_availability_worker", table_name="worker_availability_blocks")
    op.drop_table("worker_availability_blocks")

    # Rows that only exist under the new model cannot survive the narrower constraints.
    op.execute("DELETE FROM job_applications WHERE status = 'invited'")
    op.execute("DELETE FROM job_applications WHERE source = 'invitation'")
    op.drop_index("ix_job_applications_worker_source", table_name="job_applications")
    op.drop_index("uq_job_applications_active", table_name="job_applications")
    op.create_unique_constraint(
        "uq_job_applications_job_id_worker_id", "job_applications", ["job_id", "worker_id"]
    )
    op.drop_constraint("rate_unit_allowed", "job_applications", type_="check")
    op.drop_constraint("source_allowed", "job_applications", type_="check")
    op.execute(
        "ALTER TABLE job_applications DROP CONSTRAINT "
        "ck_job_applications_ck_job_applications_status_allowed"
    )
    op.execute(
        "ALTER TABLE job_applications ADD CONSTRAINT "
        "ck_job_applications_ck_job_applications_status_allowed "
        "CHECK (status IN ('applied', 'hired', 'rejected', 'withdrawn'))"
    )
    op.drop_constraint(
        "fk_job_applications_invited_by_users", "job_applications", type_="foreignkey"
    )
    op.drop_column("job_applications", "invited_by")
    op.drop_column("job_applications", "agreed_rate")
    op.drop_column("job_applications", "rate_unit")
    op.drop_column("job_applications", "source")

    op.drop_constraint("experience_years", "worker_profiles", type_="check")
    op.drop_column("worker_profiles", "experience_years")
