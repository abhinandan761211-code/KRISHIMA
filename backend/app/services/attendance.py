"""Worker attendance: check in/out on a hired application, and approval by the job owner.

Rules this module is responsible for:

* **The workday is India's**, via :func:`india_today` — the same helper the Crop Calendar
  and harvest defaults use. A shift belongs to the day the worker turned up in IST.
* **Timestamps are stored in UTC.** The workday is a date; the instants are UTC-aware
  ``datetime``s, so they are unambiguous whatever the server's local zone is.
* **One record per hired application per workday.** Enforced by the unique constraint and
  handled here, so a repeat check-in returns the original record rather than failing.
* **Repeats preserve the original timestamps.** A second check-in never moves
  ``check_in_at``; a second check-out never moves ``check_out_at``.
* **Only the hired worker** may check in/out, and **only within the job's schedule**
  (half-open ``[start_date, end_date)``).
"""

from __future__ import annotations

from datetime import UTC, date, datetime

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.activity import india_today
from app.models.attendance import WorkerAttendance
from app.models.hiring import Job, JobApplication
from app.models.user import User

HIRED = "hired"
OWNER_ROLES = ("farmer", "warehouse_operator")


def _not_found(what: str) -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, detail=f"{what} not found")


def _conflict(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, detail=detail)


def get_job(db: Session, job_id: int) -> Job:
    job = db.get(Job, job_id)
    if job is None:
        raise _not_found("Job")
    return job


def worker_application(db: Session, job_id: int, worker: User) -> JobApplication:
    """This worker's own application on the job, or 404."""
    application = db.scalars(
        select(JobApplication).where(
            JobApplication.job_id == job_id, JobApplication.worker_id == worker.id
        )
    ).first()
    if application is None:
        raise _not_found("Application")
    return application


def owned_application(db: Session, application_id: int, owner: User) -> tuple[JobApplication, Job]:
    """This owner's own application (job.employer_id), or 404 — never 403."""
    application = db.get(JobApplication, application_id)
    if application is None:
        raise _not_found("Application")
    job = db.get(Job, application.job_id)
    if job is None or job.employer_id != owner.id:
        raise _not_found("Application")
    return application, job


def _assert_scheduled(job: Job, workday: date) -> None:
    """The workday must fall inside the job's half-open ``[start_date, end_date)``."""
    if not (job.start_date <= workday < job.end_date):
        raise _conflict(
            f"Attendance can only be recorded between {job.start_date.isoformat()} and "
            f"{(job.end_date).isoformat()} (the shift ended the day before); "
            f"{workday.isoformat()} is outside this job's schedule"
        )


def _record_for(db: Session, application_id: int, workday: date) -> WorkerAttendance | None:
    return db.scalars(
        select(WorkerAttendance).where(
            WorkerAttendance.application_id == application_id,
            WorkerAttendance.workday == workday,
        )
    ).first()


def check_in(
    db: Session, worker: User, *, job_id: int, now: datetime | None = None
) -> tuple[WorkerAttendance, bool]:
    """Record today's check-in for this worker. Returns ``(record, created)``.

    A repeat returns the original record with its original ``check_in_at`` untouched.
    """
    application = worker_application(db, job_id, worker)
    if application.status != HIRED:
        raise _conflict(
            f"Only a hired application can record attendance; this one is {application.status}"
        )

    job = get_job(db, application.job_id)
    instant = now or datetime.now(UTC)
    workday = india_today(instant)
    _assert_scheduled(job, workday)

    existing = _record_for(db, application.id, workday)
    if existing is not None:
        return existing, False

    record = WorkerAttendance(
        application_id=application.id,
        job_id=job.id,
        worker_id=worker.id,
        workday=workday,
        check_in_at=instant,
    )
    savepoint = db.begin_nested()
    db.add(record)
    try:
        savepoint.commit()
    except IntegrityError:
        # A duplicate check-in raced this one; the stored record wins and its
        # check_in_at is preserved.
        savepoint.rollback()
        raced = _record_for(db, application.id, workday)
        if raced is None:  # pragma: no cover - only reachable on a lost insert
            raise
        return raced, False
    return record, True


def check_out(
    db: Session, worker: User, *, job_id: int, now: datetime | None = None
) -> tuple[WorkerAttendance, bool]:
    """Close today's record. Returns ``(record, closed)``.

    Requires a check-in first; a repeat checkout keeps the original ``check_out_at``.
    """
    application = worker_application(db, job_id, worker)
    if application.status != HIRED:
        raise _conflict(
            f"Only a hired application can record attendance; this one is {application.status}"
        )

    job = get_job(db, application.job_id)
    instant = now or datetime.now(UTC)
    workday = india_today(instant)
    _assert_scheduled(job, workday)

    record = _record_for(db, application.id, workday)
    if record is None:
        raise _conflict(
            "No check-in for today. Check in before checking out."
        )
    if record.check_out_at is not None:
        # Repeat: keep the original instant rather than extending the shift.
        return record, False
    if record.status == "approved":
        raise _conflict("This workday is already approved and cannot change")

    record.check_out_at = max(instant, record.check_in_at)
    db.flush()
    return record, True


def approve(
    db: Session, owner: User, *, attendance_id: int, now: datetime | None = None
) -> tuple[WorkerAttendance, bool]:
    """Approve a completed (checked-out) workday. Idempotent."""
    record = db.get(WorkerAttendance, attendance_id)
    if record is None:
        raise _not_found("Attendance record")
    job = db.get(Job, record.job_id)
    if job is None or job.employer_id != owner.id:
        raise _not_found("Attendance record")

    if record.check_out_at is None:
        raise _conflict("Only a completed workday (checked out) can be approved")
    if record.status == "approved":
        return record, False

    record.status = "approved"
    record.approved_by = owner.id
    record.approved_at = now or datetime.now(UTC)
    db.flush()
    return record, True


def list_for_job(
    db: Session, job_id: int, *, workday: date | None = None
) -> list[WorkerAttendance]:
    stmt = select(WorkerAttendance).where(WorkerAttendance.job_id == job_id)
    if workday is not None:
        stmt = stmt.where(WorkerAttendance.workday == workday)
    return list(
        db.scalars(
            stmt.order_by(WorkerAttendance.workday.desc(), WorkerAttendance.id.desc())
        ).all()
    )


def list_for_worker(
    db: Session, worker: User, *, job_id: int | None = None
) -> list[WorkerAttendance]:
    stmt = select(WorkerAttendance).where(WorkerAttendance.worker_id == worker.id)
    if job_id is not None:
        stmt = stmt.where(WorkerAttendance.job_id == job_id)
    return list(
        db.scalars(
            stmt.order_by(WorkerAttendance.workday.desc(), WorkerAttendance.id.desc())
        ).all()
    )
