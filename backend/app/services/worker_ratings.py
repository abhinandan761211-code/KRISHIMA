"""Work history and post-completion ratings (Find Workers).

**Work history** is scoped: a worker sees their own hires, an employer sees the hires on their
own jobs, and nobody else can read another party's history. A rating is only accepted from a
participant in a hire whose work has finished (the job's half-open end date has passed), and
each side rates the other at most once.
"""

from __future__ import annotations

from datetime import date

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.activity import india_today
from app.models.hiring import Job, JobApplication
from app.models.user import User
from app.models.worker_rating import WorkerRating

HIRED = "hired"


def _not_found(what: str = "Application") -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, detail=f"{what} not found")


def _conflict(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, detail=detail)


def _unprocessable(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=detail)


# --- work history -------------------------------------------------------------


def worker_history(db: Session, worker: User) -> list[JobApplication]:
    """A worker's own hires (and completed applications), newest first."""
    return list(
        db.scalars(
            select(JobApplication)
            .where(JobApplication.worker_id == worker.id)
            .order_by(JobApplication.start_date.desc(), JobApplication.id.desc())
        ).all()
    )


def employer_history(db: Session, employer: User) -> list[JobApplication]:
    """Every application on the employer's own jobs, newest first."""
    return list(
        db.scalars(
            select(JobApplication)
            .join(Job, Job.id == JobApplication.job_id)
            .where(Job.employer_id == employer.id)
            .order_by(JobApplication.start_date.desc(), JobApplication.id.desc())
        ).all()
    )


# --- ratings ------------------------------------------------------------------


def _application_or_404(db: Session, application_id: int) -> tuple[JobApplication, Job]:
    application = db.get(JobApplication, application_id)
    if application is None:
        raise _not_found()
    job = db.get(Job, application.job_id)
    if job is None:  # pragma: no cover - FK guarantees it
        raise _not_found()
    return application, job


def rating_target(db: Session, application_id: int, rater: User) -> tuple[JobApplication, Job, int, str]:
    """Who the caller may rate on this hire, or raise. Returns ``(app, job, ratee_id, role)``."""
    application, job = _application_or_404(db, application_id)
    if application.status != HIRED:
        raise _conflict("Only a completed hire can be rated")
    if job.employer_id == rater.id:
        return application, job, application.worker_id, "worker"
    if application.worker_id == rater.id:
        return application, job, job.employer_id, "employer"
    # Not a participant: 404, never 403.
    raise _not_found()


def _assert_work_finished(job: Job, today: date | None = None) -> None:
    day = today or india_today()
    if day < job.end_date:
        raise _conflict(
            f"This hire's work runs until {job.end_date.isoformat()}; it can be rated only "
            "after it completes"
        )


def rate(
    db: Session,
    rater: User,
    *,
    application_id: int,
    score: int,
    comment: str | None,
    today: date | None = None,
) -> tuple[WorkerRating, bool]:
    if not 1 <= score <= 5:
        raise _unprocessable("score must be between 1 and 5")
    application, job, ratee_id, role = rating_target(db, application_id, rater)
    _assert_work_finished(job, today)

    existing = db.scalars(
        select(WorkerRating).where(
            WorkerRating.application_id == application.id, WorkerRating.rater_id == rater.id
        )
    ).first()
    if existing is not None:
        # Identical resubmission is a retry; a different one is refused.
        if existing.score == score and (existing.comment or None) == (comment or None):
            return existing, False
        raise _conflict("You have already rated this hire; a rating cannot be changed")
    if ratee_id == rater.id:  # pragma: no cover - participants are distinct by construction
        raise _conflict("You cannot rate yourself")

    rating = WorkerRating(
        application_id=application.id,
        job_id=job.id,
        rater_id=rater.id,
        ratee_id=ratee_id,
        rater_role=role,
        score=score,
        comment=comment,
    )
    db.add(rating)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        won = db.scalars(
            select(WorkerRating).where(
                WorkerRating.application_id == application_id, WorkerRating.rater_id == rater.id
            )
        ).first()
        if won is None:  # pragma: no cover
            raise
        return won, False
    return rating, True


def ratings_for_user(db: Session, user_id: int) -> list[WorkerRating]:
    return list(
        db.scalars(
            select(WorkerRating)
            .where(WorkerRating.ratee_id == user_id)
            .order_by(WorkerRating.created_at.desc(), WorkerRating.id.desc())
        ).all()
    )


def rating_summary(db: Session, user_id: int) -> dict:
    row = db.execute(
        select(func.count(WorkerRating.id), func.avg(WorkerRating.score)).where(
            WorkerRating.ratee_id == user_id
        )
    ).one()
    count, average = row[0] or 0, row[1]
    return {
        "count": int(count),
        "average": round(float(average), 2) if average is not None else None,
    }


def rating_from(db: Session, application_id: int, rater_id: int) -> WorkerRating | None:
    return db.scalars(
        select(WorkerRating).where(
            WorkerRating.application_id == application_id, WorkerRating.rater_id == rater_id
        )
    ).first()


__all__ = [
    "employer_history",
    "rate",
    "rating_from",
    "rating_summary",
    "ratings_for_user",
    "worker_history",
]
