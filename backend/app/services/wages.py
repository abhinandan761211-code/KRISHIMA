"""Worker wages: earned, paid and pending, and recording a payment for an approved day.

Money rules:

* **The amount is computed here**, from the daily rate snapshotted on the application at
  hire time (``JobApplication.offered_daily_rate``). It is never taken from the client, so
  a later edit to the job's advertised rate cannot rewrite what is owed.
* **Only approved workdays earn.** ``earned = approved_days × daily_rate``.
  ``paid`` is the sum of payments; ``pending = earned − paid``.
* Decimals throughout, and ``NUMERIC(12, 2)`` in PostgreSQL.

Payment rules:

* one payment per attendance day (enforced by ``uq_wage_payments_attendance_id``);
* an identical retry returns the original record;
* a different amount, method or reference for a day already paid is a **409** — the day
  cannot be paid twice.

Access reuses the existing rules: the job owner records payments and reads the job's
wages; a worker reads their own. Anything else is a 404, never a 403.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.attendance import WorkerAttendance
from app.models.hiring import Job, JobApplication
from app.models.user import User
from app.models.wages import WagePayment
from app.services.attendance import worker_application

ZERO = Decimal("0")
APPROVED = "approved"


def _not_found(what: str) -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, detail=f"{what} not found")


def _conflict(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, detail=detail)


# --- rates --------------------------------------------------------------------


def application_for(db: Session, job_id: int, worker_id: int) -> JobApplication | None:
    return db.scalars(
        select(JobApplication).where(
            JobApplication.job_id == job_id, JobApplication.worker_id == worker_id
        )
    ).first()


def daily_rate(application: JobApplication) -> Decimal:
    """The rate in force when the worker was hired — the application's snapshot."""
    return Decimal(application.offered_daily_rate)


def agreed_rate(application: JobApplication) -> Decimal:
    """The agreed rate on the assignment (falls back to the offered daily rate)."""
    rate = application.agreed_rate
    return Decimal(rate) if rate is not None else daily_rate(application)


def rate_unit(application: JobApplication) -> str:
    return getattr(application, "rate_unit", None) or "daily"


# Payable-time rules (hourly). Documented in the module docstring of this file and the
# Worker Account README section.
# * A day's payable hours come from ``check_out_at - check_in_at``.
# * Hours are rounded to the nearest **0.25 h (15 minutes)**, half-up, to the cent.
# * A shift that crosses IST midnight is attributed **entirely to the check-in workday** (the
#   row's ``workday``), so an overnight shift is one paid day, not split across two.
HOUR_QUANTUM = Decimal("0.25")


def payable_hours(attendance: WorkerAttendance) -> Decimal:
    """Rounded payable hours for one attendance day (0 when not checked out yet)."""
    if attendance.check_out_at is None:
        return Decimal("0")
    seconds = (attendance.check_out_at - attendance.check_in_at).total_seconds()
    hours = Decimal(seconds) / Decimal(3600)
    # Round to the nearest quarter hour, half-up.
    return (hours / HOUR_QUANTUM).quantize(Decimal("1"), rounding=ROUND_HALF_UP) * HOUR_QUANTUM


def amount_for(application: JobApplication, attendance: WorkerAttendance) -> Decimal:
    """The wage for one approved day: the agreed rate per its unit."""
    rate = agreed_rate(application)
    if rate_unit(application) == "hourly":
        return (rate * payable_hours(attendance)).quantize(Decimal("0.01"))
    return rate.quantize(Decimal("0.01"))


# --- summaries ----------------------------------------------------------------


@dataclass(frozen=True)
class WageSummary:
    job_id: int
    worker_id: int
    daily_rate: Decimal
    approved_days: int
    earned: Decimal
    paid: Decimal
    pending: Decimal


def wage_summary(db: Session, *, job_id: int, application: JobApplication) -> WageSummary:
    """Earned / paid / pending for one worker on one job.

    Earned counts **approved** attendance only. Paid sums the payments recorded for those
    days. Pending is the difference, floored at zero so it never goes negative.
    """
    approved_days = int(
        db.scalar(
            select(func.count())
            .select_from(WorkerAttendance)
            .where(
                WorkerAttendance.application_id == application.id,
                WorkerAttendance.status == APPROVED,
            )
        )
        or 0
    )
    rate = agreed_rate(application)
    unit = rate_unit(application)
    if unit == "hourly":
        # Sum the per-day amount so rounding is applied per day, exactly as a payment would be.
        rows = db.scalars(
            select(WorkerAttendance).where(
                WorkerAttendance.application_id == application.id,
                WorkerAttendance.status == APPROVED,
            )
        ).all()
        earned = sum((amount_for(application, r) for r in rows), ZERO).quantize(Decimal("0.01"))
    else:
        earned = (rate * approved_days).quantize(Decimal("0.01"))

    paid = Decimal(
        db.scalar(
            select(func.coalesce(func.sum(WagePayment.amount), 0)).where(
                WagePayment.job_id == job_id, WagePayment.worker_id == application.worker_id
            )
        )
        or 0
    ).quantize(Decimal("0.01"))

    return WageSummary(
        job_id=job_id,
        worker_id=application.worker_id,
        daily_rate=rate,
        approved_days=approved_days,
        earned=earned,
        paid=paid,
        pending=max(earned - paid, ZERO),
    )


# --- payments -----------------------------------------------------------------


def payment_for_attendance(db: Session, attendance_id: int) -> WagePayment | None:
    return db.scalars(
        select(WagePayment).where(WagePayment.attendance_id == attendance_id)
    ).first()


def record_payment(
    db: Session,
    owner: User,
    *,
    attendance_id: int,
    method: str,
    reference: str | None,
    now: datetime | None = None,
) -> tuple[WagePayment, bool]:
    """Pay one approved workday. Returns ``(payment, created)``.

    The amount comes from the attendance row's application rate, not from the request.
    A replay with the same details returns the original row; different details for an
    already-paid day are a conflict.
    """
    attendance = db.get(WorkerAttendance, attendance_id)
    if attendance is None:
        raise _not_found("Attendance record")

    job = db.get(Job, attendance.job_id)
    if job is None or job.employer_id != owner.id:
        # Never confirm that someone else's record exists.
        raise _not_found("Attendance record")

    if attendance.status != APPROVED:
        raise _conflict(
            "Wages are only payable for an approved workday; this one is "
            f"{attendance.status}"
        )

    application = application_for(db, attendance.job_id, attendance.worker_id)
    if application is None:  # pragma: no cover - an attendance row implies an application
        raise _not_found("Application")
    amount = amount_for(application, attendance)
    unit = rate_unit(application)
    hours = payable_hours(attendance) if unit == "hourly" else None

    existing = payment_for_attendance(db, attendance.id)
    if existing is not None:
        same = (
            Decimal(existing.amount) == amount
            and existing.method == method
            and (existing.reference or None) == (reference or None)
        )
        if same:
            return existing, False
        raise _conflict(
            "This workday is already paid "
            f"({existing.amount} by {existing.method}); a second payment with different "
            "details is not allowed"
        )

    payment = WagePayment(
        attendance_id=attendance.id,
        job_id=job.id,
        worker_id=attendance.worker_id,
        daily_rate=amount,
        amount=amount,
        rate_unit=unit,
        hours_worked=hours,
        method=method,
        reference=(reference or None),
        recorded_by=owner.id,
        paid_at=now or datetime.now(UTC),
    )
    savepoint = db.begin_nested()
    db.add(payment)
    try:
        savepoint.commit()
    except IntegrityError:
        # A concurrent retry inserted first; resolve to that row if it matches.
        savepoint.rollback()
        raced = payment_for_attendance(db, attendance.id)
        if raced is None:  # pragma: no cover
            raise
        same = (
            Decimal(raced.amount) == amount
            and raced.method == method
            and (raced.reference or None) == (reference or None)
        )
        if same:
            return raced, False
        raise _conflict(
            "This workday is already paid; a second payment with different details is "
            "not allowed"
        ) from None
    return payment, True


def list_payments(
    db: Session,
    *,
    job_id: int | None = None,
    worker_id: int | None = None,
) -> list[WagePayment]:
    stmt = select(WagePayment)
    if job_id is not None:
        stmt = stmt.where(WagePayment.job_id == job_id)
    if worker_id is not None:
        stmt = stmt.where(WagePayment.worker_id == worker_id)
    return list(
        db.scalars(stmt.order_by(WagePayment.paid_at.desc(), WagePayment.id.desc())).all()
    )


# --- access helpers -----------------------------------------------------------


def worker_self_application(db: Session, job_id: int, worker: User) -> JobApplication:
    """This worker's own application on the job, or 404 (reuses the attendance rule)."""
    return worker_application(db, job_id, worker)


def owned_job(db: Session, job_id: int, owner: User) -> Job:
    job = db.get(Job, job_id)
    if job is None or job.employer_id != owner.id:
        raise _not_found("Job")
    return job


def approved_workdays(db: Session, application_id: int) -> list[date]:
    return list(
        db.scalars(
            select(WorkerAttendance.workday)
            .where(
                WorkerAttendance.application_id == application_id,
                WorkerAttendance.status == APPROVED,
            )
            .order_by(WorkerAttendance.workday)
        ).all()
    )


# --- worker earnings (pending vs received, daily + monthly) -------------------


@dataclass(frozen=True)
class EarningsBucketRow:
    period: str
    earned: Decimal
    received: Decimal
    days: int


@dataclass(frozen=True)
class WorkerEarningsSummary:
    worker_id: int
    pending_total: Decimal
    received_total: Decimal
    earned_total: Decimal
    approved_days: int
    paid_days: int
    daily: list[EarningsBucketRow]
    monthly: list[EarningsBucketRow]


def _approved_rows_for_worker(db: Session, worker_id: int) -> list[WorkerAttendance]:
    return list(
        db.scalars(
            select(WorkerAttendance)
            .where(
                WorkerAttendance.worker_id == worker_id,
                WorkerAttendance.status == APPROVED,
            )
            .order_by(WorkerAttendance.workday)
        ).all()
    )


def worker_earnings(db: Session, worker: User) -> WorkerEarningsSummary:
    """Pending (approved, unpaid) vs received (paid) wages, bucketed by day and month.

    * **Earned** = sum over approved days of the day's wage, dated by ``workday`` (IST).
    * **Received** = sum of payments, dated by ``paid_at`` (the day the money was recorded).
    * **Pending** = earned − received, floored at zero.
    """
    approved = _approved_rows_for_worker(db, worker.id)

    # Per-day earned, computed against each row's own application rate/unit.
    apps: dict[int, JobApplication] = {}
    day_earned: dict[date, Decimal] = {}
    for row in approved:
        app = apps.get(row.application_id)
        if app is None:
            app = db.get(JobApplication, row.application_id)
            if app is None:  # pragma: no cover - FK guarantees it
                continue
            apps[row.application_id] = app
        day_earned[row.workday] = day_earned.get(row.workday, ZERO) + amount_for(app, row)

    earned_total = sum(day_earned.values(), ZERO).quantize(Decimal("0.01"))

    payments = list(
        db.scalars(select(WagePayment).where(WagePayment.worker_id == worker.id)).all()
    )
    received_total = sum((Decimal(p.amount) for p in payments), ZERO).quantize(Decimal("0.01"))

    # Daily buckets keyed by ISO date; monthly buckets derived from the same day map.
    daily_earned: dict[str, Decimal] = {}
    daily_days: dict[str, int] = {}
    for day, amount in day_earned.items():
        key = day.isoformat()
        daily_earned[key] = daily_earned.get(key, ZERO) + amount
        daily_days[key] = daily_days.get(key, 0) + 1
    daily_received: dict[str, Decimal] = {}
    for p in payments:
        key = p.paid_at.date().isoformat()
        daily_received[key] = daily_received.get(key, ZERO) + Decimal(p.amount)

    all_days = sorted(set(daily_earned) | set(daily_received))
    daily = [
        EarningsBucketRow(
            period=key,
            earned=daily_earned.get(key, ZERO).quantize(Decimal("0.01")),
            received=daily_received.get(key, ZERO).quantize(Decimal("0.01")),
            days=daily_days.get(key, 0),
        )
        for key in all_days
    ]

    monthly_earned: dict[str, Decimal] = {}
    monthly_received: dict[str, Decimal] = {}
    monthly_days: dict[str, int] = {}
    for key, amount in daily_earned.items():
        month = key[:7]
        monthly_earned[month] = monthly_earned.get(month, ZERO) + amount
        monthly_days[month] = monthly_days.get(month, 0) + daily_days.get(key, 0)
    for key, amount in daily_received.items():
        month = key[:7]
        monthly_received[month] = monthly_received.get(month, ZERO) + amount
    all_months = sorted(set(monthly_earned) | set(monthly_received))
    monthly = [
        EarningsBucketRow(
            period=month,
            earned=monthly_earned.get(month, ZERO).quantize(Decimal("0.01")),
            received=monthly_received.get(month, ZERO).quantize(Decimal("0.01")),
            days=monthly_days.get(month, 0),
        )
        for month in all_months
    ]

    return WorkerEarningsSummary(
        worker_id=worker.id,
        pending_total=max(earned_total - received_total, ZERO),
        received_total=received_total,
        earned_total=earned_total,
        approved_days=len(approved),
        paid_days=len(payments),
        daily=daily,
        monthly=monthly,
    )
