"""Worker support cases: raise, reply, and the support-side read/reply.

A case is private to **the worker who raised it** and to **support staff** (the members holding
the support permission). No other route exposes a case's details. A case is always tied to one of
the worker's own hired applications, so it can only concern work that is genuinely theirs.

Status: ``open`` → ``resolved`` | ``closed``. A worker reply to a resolved case reopens it, so a
worker is never stuck with a closed thread they cannot continue.
"""

from __future__ import annotations

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.hiring import Job, JobApplication
from app.models.user import User
from app.models.worker_case import WorkerCase, WorkerCaseMessage

WORKER = "worker"
SUPPORT = "support"


def _not_found() -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, detail="Case not found")


def _conflict(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, detail=detail)


def create_case(
    db: Session,
    worker: User,
    *,
    application_id: int,
    category: str,
    subject: str,
    body: str,
) -> WorkerCase:
    """Open a case against one of the worker's own applications."""
    application = db.get(JobApplication, application_id)
    if application is None or application.worker_id != worker.id:
        # Never confirm that someone else's application exists.
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Application not found")
    job = db.get(Job, application.job_id)
    if job is None:  # pragma: no cover - FK guarantees it
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Application not found")

    case = WorkerCase(
        worker_id=worker.id,
        application_id=application.id,
        job_id=job.id,
        category=category,
        subject=subject,
        status="open",
    )
    db.add(case)
    db.flush()
    db.add(
        WorkerCaseMessage(
            case_id=case.id, author_id=worker.id, author_role=WORKER, body=body
        )
    )
    db.flush()
    return case


def _worker_case_or_404(db: Session, case_id: int, worker: User) -> WorkerCase:
    case = db.get(WorkerCase, case_id)
    if case is None or case.worker_id != worker.id:
        raise _not_found()
    return case


def worker_case(db: Session, case_id: int, worker: User) -> WorkerCase:
    return _worker_case_or_404(db, case_id, worker)


def list_worker_cases(
    db: Session, worker: User, *, status_filter: str | None = None, limit: int = 20, offset: int = 0
) -> tuple[list[WorkerCase], int]:
    conditions = [WorkerCase.worker_id == worker.id]
    if status_filter:
        conditions.append(WorkerCase.status == status_filter)
    total = db.scalar(select(func.count()).select_from(WorkerCase).where(*conditions)) or 0
    rows = list(
        db.scalars(
            select(WorkerCase)
            .where(*conditions)
            .order_by(WorkerCase.updated_at.desc(), WorkerCase.id.desc())
            .limit(limit)
            .offset(offset)
        ).all()
    )
    return rows, total


def add_worker_reply(db: Session, case: WorkerCase, worker: User, body: str) -> WorkerCaseMessage:
    if case.status == "closed":
        raise _conflict("This case is closed; open a new case instead")
    message = WorkerCaseMessage(
        case_id=case.id, author_id=worker.id, author_role=WORKER, body=body
    )
    db.add(message)
    # A worker reply reopens a resolved case so the thread stays actionable.
    if case.status == "resolved":
        case.status = "open"
    db.flush()
    return message


# --- support side -------------------------------------------------------------


def _support_case_or_404(db: Session, case_id: int) -> WorkerCase:
    case = db.get(WorkerCase, case_id)
    if case is None:
        raise _not_found()
    return case


def support_case(db: Session, case_id: int) -> WorkerCase:
    return _support_case_or_404(db, case_id)


def list_support_cases(
    db: Session,
    *,
    status_filter: str | None = None,
    category: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[WorkerCase], int]:
    conditions = []
    if status_filter:
        conditions.append(WorkerCase.status == status_filter)
    if category:
        conditions.append(WorkerCase.category == category)
    total = db.scalar(select(func.count()).select_from(WorkerCase).where(*conditions)) or 0
    rows = list(
        db.scalars(
            select(WorkerCase)
            .where(*conditions)
            .order_by(WorkerCase.status.asc(), WorkerCase.created_at.asc())
            .limit(limit)
            .offset(offset)
        ).all()
    )
    return rows, total


def add_support_reply(
    db: Session, case: WorkerCase, operator: User, body: str, *, resolve: bool = False
) -> WorkerCaseMessage:
    message = WorkerCaseMessage(
        case_id=case.id, author_id=operator.id, author_role=SUPPORT, body=body
    )
    db.add(message)
    if resolve and case.status == "open":
        case.status = "resolved"
    db.flush()
    return message


def messages_for(db: Session, case_id: int) -> list[WorkerCaseMessage]:
    return list(
        db.scalars(
            select(WorkerCaseMessage)
            .where(WorkerCaseMessage.case_id == case_id)
            .order_by(WorkerCaseMessage.id)
        ).all()
    )
