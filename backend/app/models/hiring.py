"""SQLAlchemy models for worker profiles, jobs, and applications (Phase 5B).

Date ranges are half-open ``[start_date, end_date)`` throughout — see
``app/core/hiring.py``.

Capacity/availability is enforced in ``app/services/hiring.py`` by locking **user**
rows in ascending id order (a consistent global order across hiring and cancellation),
then locking the job row. That ordering is what lets one transaction safely hold both
"is there a free position?" and "is this worker free on these dates?".
"""

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

# INR per day (daily wage / offered daily rate).
DAILY_RATE = Numeric(10, 2)


class WorkerProfile(Base):
    __tablename__ = "worker_profiles"
    __table_args__ = (
        # One profile per worker account.
        UniqueConstraint("user_id", name="uq_worker_profiles_user_id"),
        CheckConstraint("expected_daily_rate > 0", name="daily_rate_positive"),
        CheckConstraint("cardinality(skills) > 0", name="skills_not_empty"),
        CheckConstraint(
            "experience_years IS NULL OR experience_years BETWEEN 0 AND 70",
            name="experience_years",
        ),
        Index("ix_worker_profiles_district", "district"),
        Index("ix_worker_profiles_skills", "skills", postgresql_using="gin"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    district: Mapped[str] = mapped_column(String(96), nullable=False)
    # Lower-cased skill slugs, e.g. {"harvesting", "tractor_driving"}.
    skills: Mapped[list[str]] = mapped_column(ARRAY(String(48)), nullable=False)
    expected_daily_rate: Mapped[Decimal] = mapped_column(DAILY_RATE, nullable=False)
    bio: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Optional years of experience; NULL means "not stated".
    experience_years: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_available: Mapped[bool] = mapped_column(nullable=False, server_default="true")

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (
        CheckConstraint("workers_needed > 0", name="workers_needed_positive"),
        CheckConstraint("offered_daily_rate > 0", name="daily_rate_positive"),
        # Half-open range: start inclusive, end exclusive.
        CheckConstraint("end_date > start_date", name="date_range_valid"),
        CheckConstraint("status IN ('open', 'closed')", name="status_allowed"),
        Index("ix_jobs_search", "status", "district", "required_skill"),
        Index("ix_jobs_employer_id", "employer_id"),
        Index("ix_jobs_dates", "start_date", "end_date"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    employer_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    title: Mapped[str] = mapped_column(String(140), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    district: Mapped[str] = mapped_column(String(96), nullable=False)
    required_skill: Mapped[str] = mapped_column(String(48), nullable=False)

    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    workers_needed: Mapped[int] = mapped_column(nullable=False)
    offered_daily_rate: Mapped[Decimal] = mapped_column(DAILY_RATE, nullable=False)

    status: Mapped[str] = mapped_column(String(8), nullable=False, server_default="open")
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class JobApplication(Base):
    __tablename__ = "job_applications"
    __table_args__ = (
        # One *active* application/invitation/hire per worker per job. Enforced by a partial
        # unique index (status IN active), so a worker may re-apply after a withdrawal or a
        # rejection but can never hold two live claims on the same job.
        Index(
            "uq_job_applications_active",
            "job_id",
            "worker_id",
            unique=True,
            postgresql_where=text("status IN ('applied', 'invited', 'hired')"),
        ),
        CheckConstraint(
            "status IN ('applied', 'invited', 'hired', 'rejected', 'withdrawn')",
            name="ck_job_applications_ck_job_applications_status_allowed",
        ),
        CheckConstraint(
            "source IN ('application', 'invitation')",
            name="ck_job_applications_source_allowed",
        ),
        CheckConstraint(
            "rate_unit IN ('daily', 'hourly')",
            name="ck_job_applications_rate_unit_allowed",
        ),
        CheckConstraint(
            "cancelled_by IS NULL OR cancelled_by IN ('employer', 'worker')",
            name="ck_job_applications_ck_job_applications_cancelled_by_allowed",
        ),
        Index("ix_applications_worker_id", "worker_id"),
        Index("ix_applications_job_status", "job_id", "status"),
        Index("ix_applications_worker_status", "worker_id", "status"),
        Index("ix_job_applications_worker_source", "worker_id", "source", "status"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    job_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False
    )
    worker_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )

    # Snapshot of the terms the worker applied for.
    offered_daily_rate: Mapped[Decimal] = mapped_column(DAILY_RATE, nullable=False)
    # The rate agreed on the assignment: ``agreed_rate`` per ``rate_unit``.
    agreed_rate: Mapped[Decimal] = mapped_column(DAILY_RATE, nullable=False)
    rate_unit: Mapped[str] = mapped_column(String(8), nullable=False, server_default="daily")
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    job_title: Mapped[str] = mapped_column(String(140), nullable=False)
    district: Mapped[str] = mapped_column(String(96), nullable=False)
    required_skill: Mapped[str] = mapped_column(String(48), nullable=False)

    # ``application`` when the worker applied; ``invitation`` when the employer invited them.
    source: Mapped[str] = mapped_column(
        String(12), nullable=False, server_default="application"
    )
    invited_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    status: Mapped[str] = mapped_column(String(12), nullable=False, server_default="applied")
    message: Mapped[str | None] = mapped_column(Text, nullable=True)

    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_by: Mapped[str | None] = mapped_column(String(12), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class WorkerAvailabilityBlock(Base):
    """A window ``[start_date, end_date)`` the worker is **not** available for work.

    Absence of blocks means "bookable on any date" — the pre-existing behaviour — so adding
    this table does not change what an existing worker can apply for. A hire whose dates
    overlap a block is refused (see ``app/services/hiring.py``).
    """

    __tablename__ = "worker_availability_blocks"
    __table_args__ = (
        CheckConstraint("end_date > start_date", name="ck_worker_availability_range_valid"),
        UniqueConstraint(
            "worker_id", "start_date", "end_date", name="uq_worker_availability_window"
        ),
        Index("ix_worker_availability_worker", "worker_id", "start_date"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    worker_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
