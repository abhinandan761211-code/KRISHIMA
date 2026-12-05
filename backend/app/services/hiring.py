"""Job hiring: capacity, worker availability, and cancellation (Phase 5B).

Lock ordering
-------------
Every operation that needs more than one row locks them in the **same global order**:

    1. ``users`` rows, ascending ``id``  (the worker, and the employer when it must be
       locked too)
    2. the ``jobs`` row

Two decisions need this:

* **Capacity** — does this job still have a free position?
* **Availability** — is this worker already hired for overlapping dates elsewhere?

Both are read inside the same transaction, after the locks. Because every hiring
transaction locks the *worker's* user row first, two employers hiring the same worker
for overlapping dates serialise on that row: the second one re-reads the hires after
the first commits and sees the conflict. Likewise, two applicants for the last
position serialise on the job row.

Cancellation takes the same path (user rows, then job row) so a cancel racing a hire
cannot interleave: whoever gets the locks first wins, and the other sees the new state.
Nothing is granted without both checks passing, so capacity can never be exceeded and
a worker can never be double-booked.
"""

from datetime import UTC, date, datetime

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.activity import india_today
from app.core.hiring import (
    ApplicationSource,
    ApplicationStatus,
    HireCancelledBy,
    JobStatus,
)
from app.models.hiring import Job, JobApplication, WorkerAvailabilityBlock
from app.models.user import User


def today_utc() -> date:
    """The single definition of "today" for hiring business-date rules.

    This is the **Asia/Kolkata** calendar date, via the same ``india_today`` helper the
    Crop Calendar, harvest defaults and worker attendance use. Hiring and attendance must
    agree on which day it is, or a job could be bookable on a day attendance refuses.

    Only *business dates* use it. Event timestamps (``decided_at``, ``cancelled_at``)
    stay UTC instants — see each call site.

    The name is kept because callers already import it; ``india_today()`` is the clearer
    spelling for new code.
    """
    return india_today()


def _lock_users(db: Session, user_ids: list[int]) -> None:
    """Lock user rows in ascending id order — the first half of the global order."""
    for uid in sorted(set(user_ids)):
        db.execute(select(User.id).where(User.id == uid).with_for_update()).first()


def lock_for_hiring(db: Session, job: Job, worker_id: int) -> Job:
    """Lock worker user row(s) then the job row, in the global order.

    Returns the freshly locked job (callers must use the returned instance so the
    attributes reflect the state under lock).
    """
    _lock_users(db, [worker_id, job.employer_id])
    locked_job = db.scalars(select(Job).where(Job.id == job.id).with_for_update()).first()
    if locked_job is None:  # pragma: no cover - FK guarantees it exists
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Job not found")
    return locked_job


def hired_count(db: Session, job_id: int, *, exclude_application_id: int | None = None) -> int:
    stmt = (
        select(func.count())
        .select_from(JobApplication)
        .where(
            JobApplication.job_id == job_id,
            JobApplication.status == ApplicationStatus.HIRED.value,
        )
    )
    if exclude_application_id is not None:
        stmt = stmt.where(JobApplication.id != exclude_application_id)
    return db.scalar(stmt) or 0


def remaining_positions(db: Session, job: Job) -> int:
    return max(0, job.workers_needed - hired_count(db, job.id))


def hire(
    db: Session, application: JobApplication, employer: User, job: Job
) -> JobApplication:
    """Hire an applicant, checking job capacity and worker availability atomically.

    Must be called inside a transaction; the caller commits.
    """
    if application.status == ApplicationStatus.HIRED.value:
        # Idempotent: a repeat hire is a no-op.
        return application
    if application.status not in (
        ApplicationStatus.APPLIED.value,
        ApplicationStatus.INVITED.value,
    ):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail=f"Application is '{application.status}' and cannot be hired",
        )

    job = lock_for_hiring(db, job, application.worker_id)

    if job.status != JobStatus.OPEN.value:
        raise HTTPException(
            status.HTTP_409_CONFLICT, detail="Job is closed; hiring is no longer possible"
        )

    # 1) Capacity — under the job row lock, so the last position cannot be taken twice.
    filled = hired_count(db, job.id)
    if filled >= job.workers_needed:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail=(
                f"All {job.workers_needed} position(s) on this job are filled"
            ),
        )

    # 2) Availability — the worker must not already be hired for overlapping dates.
    conflicts = find_conflicts(
        db,
        worker_id=application.worker_id,
        start=application.start_date,
        end=application.end_date,
        exclude_application_id=application.id,
    )
    if conflicts:
        other = conflicts[0]
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail=(
                f"Worker is already hired on '{other.job_title}' "
                f"({other.start_date.isoformat()} → {other.end_date.isoformat()}), "
                "which overlaps these dates"
            ),
        )

    # 3) Declared availability — the dates must not fall in one of the worker's blocks.
    block = availability_conflict(
        db, worker_id=application.worker_id, start=application.start_date, end=application.end_date
    )
    if block is not None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail=(
                "Worker has marked themselves unavailable "
                f"({block.start_date.isoformat()} → {block.end_date.isoformat()}), which "
                "overlaps these dates"
            ),
        )

    application.status = ApplicationStatus.HIRED.value
    application.decided_at = datetime.now(UTC)
    db.flush()
    return application


def reject(db: Session, application: JobApplication) -> JobApplication:
    if application.status == ApplicationStatus.REJECTED.value:
        return application
    if application.status != ApplicationStatus.APPLIED.value:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail=f"Application is '{application.status}' and cannot be rejected",
        )
    application.status = ApplicationStatus.REJECTED.value
    application.decided_at = datetime.now(UTC)
    db.flush()
    return application


def withdraw(db: Session, application: JobApplication, worker: User) -> JobApplication:
    """A worker withdraws a **pending** application (never an active hire)."""
    if application.status == ApplicationStatus.WITHDRAWN.value:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="Application already withdrawn")
    if application.status == ApplicationStatus.HIRED.value:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail="You have been hired for this job; cancel the hire instead of withdrawing",
        )
    if application.status != ApplicationStatus.APPLIED.value:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail=f"Application is '{application.status}' and cannot be withdrawn",
        )
    application.status = ApplicationStatus.WITHDRAWN.value
    application.cancelled_at = datetime.now(UTC)
    application.cancelled_by = HireCancelledBy.WORKER.value
    db.flush()
    return application


def cancel_hire(
    db: Session,
    application: JobApplication,
    actor: User,
    cancelled_by: HireCancelledBy,
) -> JobApplication:
    """Cancel a hire before its start date, releasing the position exactly once."""
    if application.status != ApplicationStatus.HIRED.value:
        if application.status == ApplicationStatus.APPLIED.value:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                detail="This application is not a hire; withdraw it instead",
            )
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail=f"Application is '{application.status}' and has no active hire to cancel",
        )

    job = db.get(Job, application.job_id)
    if job is None:  # pragma: no cover
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Job not found")

    # Same lock order as hiring: user rows first, then the job row.
    job = lock_for_hiring(db, job, application.worker_id)
    db.refresh(application)

    if application.status != ApplicationStatus.HIRED.value:  # pragma: no cover - re-read
        raise HTTPException(status.HTTP_409_CONFLICT, detail="Hire is no longer active")

    today = today_utc()
    if application.end_date <= today:
        raise HTTPException(
            status.HTTP_409_CONFLICT, detail="This job has already finished"
        )
    if application.start_date <= today:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail=(
                "Hires can only be cancelled before the start date "
                f"({application.start_date.isoformat()})"
            ),
        )

    application.status = ApplicationStatus.WITHDRAWN.value
    application.cancelled_at = datetime.now(UTC)
    application.cancelled_by = cancelled_by.value
    db.flush()
    return application


def find_conflicts(
    db: Session,
    *,
    worker_id: int,
    start: date,
    end: date,
    exclude_application_id: int | None = None,
) -> list[JobApplication]:
    """Active hires for this worker that overlap ``[start, end)``.

    Filtering on overlapping *ranges* in SQL (rather than fetching everything) keeps
    this cheap, and the half-open comparison means adjacent jobs do not conflict.
    """
    stmt = select(JobApplication).where(
        JobApplication.worker_id == worker_id,
        JobApplication.status == ApplicationStatus.HIRED.value,
        JobApplication.start_date < end,
        JobApplication.end_date > start,
    )
    if exclude_application_id is not None:
        stmt = stmt.where(JobApplication.id != exclude_application_id)
    return list(db.scalars(stmt).all())


def overlapping_hire_count(db: Session, job: Job, worker_id: int) -> int:
    """Used by tests/debugging: how many of this worker's hires overlap ``job``."""
    return len(
        find_conflicts(db, worker_id=worker_id, start=job.start_date, end=job.end_date)
    )


# --- availability blocks ------------------------------------------------------ #


def availability_conflict(
    db: Session, *, worker_id: int, start: date, end: date
) -> WorkerAvailabilityBlock | None:
    """The worker's first block overlapping ``[start, end)``, or ``None``.

    Overlap is half-open, so a block ending the day a job starts does **not** conflict.
    A worker with no blocks is bookable on any date (pre-existing behaviour preserved).
    """
    return db.scalars(
        select(WorkerAvailabilityBlock)
        .where(
            WorkerAvailabilityBlock.worker_id == worker_id,
            WorkerAvailabilityBlock.start_date < end,
            WorkerAvailabilityBlock.end_date > start,
        )
        .order_by(WorkerAvailabilityBlock.start_date)
    ).first()


# --- invitations -------------------------------------------------------------- #


def invite(
    db: Session, job: Job, *, invited_by: User, worker_id: int, message: str | None = None
) -> tuple[JobApplication, bool]:
    """Employer invites a worker to a job they own. Returns ``(invitation, created)``.

    At most one *active* claim per (job, worker): if the worker is already hired there is
    nothing to do (409); an existing pending invitation is returned unchanged (idempotent). If
    the worker previously withdrew or was rejected, that row is **revived** into a fresh
    invitation rather than inserted beside it, so the partial unique index stays satisfied.
    """
    if job.status != JobStatus.OPEN.value:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="Job is closed")
    if job.end_date <= today_utc():
        raise HTTPException(
            status.HTTP_409_CONFLICT, detail="This job has already finished"
        )

    worker = db.get(User, worker_id)
    if worker is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Worker not found")
    if not worker.has_role(_worker_role()):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, detail="That user is not a worker"
        )

    existing = db.scalars(
        select(JobApplication)
        .where(JobApplication.job_id == job.id, JobApplication.worker_id == worker_id)
        .with_for_update()
    ).first()
    if existing is not None:
        if existing.status == ApplicationStatus.HIRED.value:
            raise HTTPException(
                status.HTTP_409_CONFLICT, detail="This worker is already hired for this job"
            )
        if existing.status in (
            ApplicationStatus.APPLIED.value,
            ApplicationStatus.INVITED.value,
        ):
            # Already on the job — one live claim only; return it unchanged.
            return existing, False
        # withdrawn / rejected: revive this row into a fresh invitation.
        existing.status = ApplicationStatus.INVITED.value
        existing.source = ApplicationSource.INVITATION.value
        existing.invited_by = invited_by.id
        existing.message = message
        existing.decided_at = None
        existing.cancelled_at = None
        existing.cancelled_by = None
        db.flush()
        return existing, False

    invitation = JobApplication(
        job_id=job.id,
        worker_id=worker_id,
        offered_daily_rate=job.offered_daily_rate,
        agreed_rate=job.offered_daily_rate,
        rate_unit="daily",
        start_date=job.start_date,
        end_date=job.end_date,
        job_title=job.title,
        district=job.district,
        required_skill=job.required_skill,
        source=ApplicationSource.INVITATION.value,
        invited_by=invited_by.id,
        status=ApplicationStatus.INVITED.value,
        message=message,
    )
    savepoint = db.begin_nested()
    db.add(invitation)
    try:
        savepoint.commit()
    except IntegrityError:
        savepoint.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT, detail="An invitation or application already exists"
        ) from None
    return invitation, True


def accept_invitation(
    db: Session, invitation: JobApplication, worker: User, job: Job
) -> JobApplication:
    """The invited worker accepts: this is a hire, under the same capacity/overlap checks."""
    if invitation.worker_id != worker.id:  # pragma: no cover - caller checks first
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Invitation not found")
    if invitation.status == ApplicationStatus.HIRED.value:
        return invitation
    if invitation.status != ApplicationStatus.INVITED.value:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail=f"Invitation is '{invitation.status}' and cannot be accepted",
        )
    return hire(db, invitation, db.get(User, job.employer_id), job)  # type: ignore[arg-type]


def decline_invitation(
    db: Session, invitation: JobApplication, worker: User
) -> JobApplication:
    """The invited worker declines (→ rejected, decided now)."""
    if invitation.status == ApplicationStatus.REJECTED.value:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="Invitation already declined")
    if invitation.status != ApplicationStatus.INVITED.value:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail=f"Invitation is '{invitation.status}' and cannot be declined",
        )
    invitation.status = ApplicationStatus.REJECTED.value
    invitation.decided_at = datetime.now(UTC)
    db.flush()
    return invitation


def _worker_role():
    from app.core.roles import Role

    return Role.WORKER


__all__ = [
    "HireCancelledBy",
    "accept_invitation",
    "availability_conflict",
    "cancel_hire",
    "decline_invitation",
    "find_conflicts",
    "hire",
    "hired_count",
    "invite",
    "overlapping_hire_count",
    "reject",
    "remaining_positions",
    "today_utc",
    "withdraw",
]
