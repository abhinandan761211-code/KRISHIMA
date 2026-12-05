"""Wage payments for approved attendance days (Phase 30).

One payment per **attendance day**. The amount is calculated server-side from the daily
rate snapshotted on the application at hire time, never taken from the client, and stored
in PostgreSQL ``NUMERIC`` like every other money column in the app.

A replayed submission (same amount, method and reference) returns the original row rather
than creating a second payment; a *different* amount, method or reference for a day that
is already paid is a conflict, so a day can never be paid twice.
"""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Numeric,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

# INR. Same precision as the job/application daily rate and totals elsewhere.
MONEY = Numeric(12, 2)

PAYMENT_METHODS = ("cash", "upi", "bank_transfer", "other")


class WagePayment(Base):
    __tablename__ = "wage_payments"
    __table_args__ = (
        # One payment record per attendance day.
        UniqueConstraint("attendance_id", name="uq_wage_payments_attendance_id"),
        CheckConstraint("amount > 0", name="ck_wage_payments_amount_positive"),
        CheckConstraint(
            "method IN ('cash', 'upi', 'bank_transfer', 'other')",
            name="ck_wage_payments_method_allowed",
        ),
        CheckConstraint(
            "rate_unit IN ('daily', 'hourly')",
            name="rate_unit_allowed",
        ),
        Index("ix_wage_payments_job_id", "job_id"),
        Index("ix_wage_payments_worker_id", "worker_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    attendance_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("worker_attendance.id", ondelete="CASCADE"),
        nullable=False,
    )
    # Copied from the attendance row so a job's or worker's wages need no join.
    job_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False
    )
    worker_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    # The daily rate in force when the worker was hired, snapshotted onto the payment.
    daily_rate: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    # The unit the assignment was paid in, and the payable-time figure for an hourly day.
    rate_unit: Mapped[str] = mapped_column(String(8), nullable=False, server_default="daily")
    hours_worked: Mapped[Decimal | None] = mapped_column(Numeric(6, 2), nullable=True)
    method: Mapped[str] = mapped_column(String(16), nullable=False)
    reference: Mapped[str | None] = mapped_column(String(120), nullable=True)
    # Who recorded the payment: the job owner.
    recorded_by: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    paid_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
