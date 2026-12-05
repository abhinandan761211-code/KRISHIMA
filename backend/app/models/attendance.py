"""Worker attendance on a hired job application (Phase 29).

One row per **hired application per workday**. ``workday`` is the **Asia/Kolkata**
calendar date, because a shift belongs to the day the worker turned up, not to whatever
date the server happens to be in. ``check_in_at`` and ``check_out_at`` are stored in UTC
(``TIMESTAMPTZ``), so the instants stay unambiguous across hosts.

A job's dates are half-open ``[start_date, end_date)`` like the rest of hiring, so the
last bookable workday is ``end_date - 1``.
"""

from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

ATTENDANCE_STATUSES = ("present", "approved")


class WorkerAttendance(Base):
    __tablename__ = "worker_attendance"
    __table_args__ = (
        # One attendance record per hired application per workday.
        UniqueConstraint(
            "application_id", "workday", name="uq_worker_attendance_application_workday"
        ),
        CheckConstraint(
            "status IN ('present', 'approved')", name="ck_worker_attendance_status_allowed"
        ),
        # A checkout cannot precede its own check-in.
        CheckConstraint(
            "check_out_at IS NULL OR check_out_at >= check_in_at",
            name="ck_worker_attendance_checkout_after_checkin",
        ),
        Index("ix_worker_attendance_worker_id", "worker_id", "workday"),
        Index("ix_worker_attendance_job_id", "job_id", "workday"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    application_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("job_applications.id", ondelete="CASCADE"), nullable=False
    )
    # Copied from the application so a worker's own list and a job owner's list both
    # need no join.
    job_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False
    )
    worker_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    # The Asia/Kolkata calendar date this shift belongs to.
    workday: Mapped[date] = mapped_column(Date, nullable=False)
    check_in_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    check_out_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    status: Mapped[str] = mapped_column(
        String(12), nullable=False, server_default="present"
    )
    approved_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )
