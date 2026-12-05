"""Worker Account: invitations, availability, My Work, dashboard, earnings, support cases.

All routes are **additive** over Phase 5B/29/30. They reuse the existing assignment record
(``job_applications``), the existing capacity/overlap checks (``app/services/hiring.py``), and
the existing notifications. Business dates are **Asia/Kolkata** (``india_today``); event instants
stay UTC.

| Method | Path | Who |
| --- | --- | --- |
| `POST` | `/hiring/jobs/{job_id}/invitations` | employer — invite a worker to a job you own |
| `GET`  | `/hiring/jobs/{job_id}/invitations` | employer — pending invitations on your job |
| `GET`  | `/hiring/invitations/mine` | worker — invitations to accept/decline |
| `POST` | `/hiring/invitations/{id}/accept` | invited worker — accept (becomes a hire) |
| `POST` | `/hiring/invitations/{id}/decline` | invited worker — decline |
| `GET`  | `/hiring/availability` | worker — your unavailability windows |
| `PUT`  | `/hiring/availability` | worker — add a window |
| `DELETE` | `/hiring/availability/{id}` | worker — remove a window |
| `GET`  | `/hiring/my-work` | worker — current / upcoming / completed |
| `GET`  | `/hiring/dashboard` | worker — summary counts and wage totals |
| `GET`  | `/hiring/earnings` | worker — pending/received, daily + monthly |
| `POST` | `/hiring/worker-cases` | worker — raise a case on your own assignment |
| `GET`  | `/hiring/worker-cases` | worker — your cases |
| `GET`  | `/hiring/worker-cases/{id}` | worker — one case with its thread |
| `POST` | `/hiring/worker-cases/{id}/reply` | worker — reply |
| `GET`  | `/support/worker-cases` | support staff — queue |
| `GET`  | `/support/worker-cases/{id}` | support staff — one case |
| `POST` | `/support/worker-cases/{id}/reply` | support staff — reply / resolve |
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select

from app.api.deps import (
    DbSession,
    SupportOperator,
    require_any_role,
    require_roles,
)
from app.core.activity import india_today
from app.core.hiring import ApplicationStatus
from app.core.roles import Role
from app.models.hiring import Job, JobApplication, WorkerAvailabilityBlock, WorkerProfile
from app.models.notification import Notification
from app.models.user import User
from app.schemas.hiring import (
    ApplicationRead,
    AvailabilityPage,
    AvailabilityRead,
    AvailabilityUpsert,
    InvitationCreate,
    MyWorkGroups,
    MyWorkItem,
    WorkerCaseCreate,
    WorkerCaseMessageRead,
    WorkerCasePage,
    WorkerCaseRead,
    WorkerCaseReply,
    WorkerDashboard,
    WorkerEarnings,
    EarningsBucket,
)
from app.services import hiring as hiring_service
from app.services import wages as wages_service
from app.services import worker_cases as case_service
from app.services.notifications import notify_hiring

router = APIRouter(prefix="/hiring", tags=["worker account"])
support_router = APIRouter(prefix="/support", tags=["pilot support"])

WorkerUser = Annotated[User, Depends(require_roles(Role.WORKER))]
EmployerUser = Annotated[User, Depends(require_any_role(Role.FARMER, Role.WAREHOUSE_OPERATOR))]

HIRED = ApplicationStatus.HIRED.value
INVITED = ApplicationStatus.INVITED.value


def _owned_job(db, job_id: int, employer: User) -> Job:
    job = db.get(Job, job_id)
    if job is None or job.employer_id != employer.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Job not found")
    return job


# --- invitations --------------------------------------------------------------


@router.post(
    "/jobs/{job_id}/invitations",
    response_model=ApplicationRead,
    status_code=status.HTTP_201_CREATED,
    summary="Invite a worker to a job you own (employer)",
    responses={
        404: {"description": "Job or worker not found, or not your job"},
        409: {"description": "Job closed/finished, worker already hired, or already claimed"},
        422: {"description": "The invited user is not a worker"},
    },
)
def invite_worker(
    job_id: int, payload: InvitationCreate, employer: EmployerUser, db: DbSession
):
    job = _owned_job(db, job_id, employer)
    invitation, created = hiring_service.invite(
        db, job, invited_by=employer, worker_id=payload.worker_id, message=payload.message
    )
    if created:
        notify_hiring(
            db,
            user_id=payload.worker_id,
            kind="job_invitation",
            event_key=f"invitation:{invitation.id}:sent",
            payload={
                "application_id": invitation.id,
                "job_id": job.id,
                "job_title": job.title,
                "employer_id": employer.id,
                "start_date": job.start_date.isoformat(),
                "end_date": job.end_date.isoformat(),
                "offered_daily_rate": str(job.offered_daily_rate),
            },
        )
    db.commit()
    db.refresh(invitation)
    return invitation


@router.get(
    "/jobs/{job_id}/invitations",
    response_model=list[ApplicationRead],
    summary="Pending invitations on your job (employer)",
    responses={404: {"description": "Job not found or not yours"}},
)
def job_invitations(job_id: int, employer: EmployerUser, db: DbSession):
    job = _owned_job(db, job_id, employer)
    return list(
        db.scalars(
            select(JobApplication)
            .where(JobApplication.job_id == job.id, JobApplication.status == INVITED)
            .order_by(JobApplication.id.desc())
        ).all()
    )


@router.get(
    "/invitations/mine",
    response_model=list[ApplicationRead],
    summary="Invitations waiting for your answer (worker)",
)
def my_invitations(worker: WorkerUser, db: DbSession, only_pending: bool = True):
    conditions = [JobApplication.worker_id == worker.id, JobApplication.source == "invitation"]
    if only_pending:
        conditions.append(JobApplication.status == INVITED)
    return list(
        db.scalars(
            select(JobApplication)
            .where(*conditions)
            .order_by(JobApplication.id.desc())
        ).all()
    )


@router.post(
    "/invitations/{invitation_id}/accept",
    response_model=ApplicationRead,
    summary="Accept an invitation (invited worker) — becomes a hire",
    responses={
        404: {"description": "Invitation not found or not yours"},
        409: {"description": "Not a pending invitation, capacity full, or dates clash"},
    },
)
def accept_invitation(invitation_id: int, worker: WorkerUser, db: DbSession):
    invitation = db.scalars(
        select(JobApplication).where(JobApplication.id == invitation_id).with_for_update()
    ).first()
    if invitation is None or invitation.worker_id != worker.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Invitation not found")
    job = db.get(Job, invitation.job_id)
    if job is None:  # pragma: no cover
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Invitation not found")
    hiring_service.accept_invitation(db, invitation, worker, job)
    notify_hiring(
        db,
        user_id=job.employer_id,
        kind="invitation_decided",
        event_key=f"invitation:{invitation.id}:accepted",
        payload={"application_id": invitation.id, "job_id": job.id, "decision": "accepted"},
    )
    db.commit()
    db.refresh(invitation)
    return invitation


@router.post(
    "/invitations/{invitation_id}/decline",
    response_model=ApplicationRead,
    summary="Decline an invitation (invited worker)",
    responses={404: {"description": "Invitation not found or not yours"}},
)
def decline_invitation(invitation_id: int, worker: WorkerUser, db: DbSession):
    invitation = db.scalars(
        select(JobApplication).where(JobApplication.id == invitation_id).with_for_update()
    ).first()
    if invitation is None or invitation.worker_id != worker.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Invitation not found")
    job = db.get(Job, invitation.job_id)
    hiring_service.decline_invitation(db, invitation, worker)
    if job is not None:
        notify_hiring(
            db,
            user_id=job.employer_id,
            kind="invitation_decided",
            event_key=f"invitation:{invitation.id}:declined",
            payload={"application_id": invitation.id, "job_id": job.id, "decision": "declined"},
        )
    db.commit()
    db.refresh(invitation)
    return invitation


# --- availability -------------------------------------------------------------


@router.get(
    "/availability",
    response_model=AvailabilityPage,
    summary="Your unavailability windows (worker)",
)
def list_availability(worker: WorkerUser, db: DbSession) -> AvailabilityPage:
    items = list(
        db.scalars(
            select(WorkerAvailabilityBlock)
            .where(WorkerAvailabilityBlock.worker_id == worker.id)
            .order_by(WorkerAvailabilityBlock.start_date)
        ).all()
    )
    return AvailabilityPage(items=[AvailabilityRead.model_validate(i) for i in items], total=len(items))


@router.put(
    "/availability",
    response_model=AvailabilityRead,
    status_code=status.HTTP_201_CREATED,
    summary="Mark a window [start, end) as unavailable (worker)",
    responses={409: {"description": "An identical window already exists"}},
)
def add_availability(payload: AvailabilityUpsert, worker: WorkerUser, db: DbSession):
    from sqlalchemy.exc import IntegrityError

    block = WorkerAvailabilityBlock(
        worker_id=worker.id,
        start_date=payload.start_date,
        end_date=payload.end_date,
        reason=payload.reason,
    )
    db.add(block)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT, detail="You already marked this exact window unavailable"
        ) from None
    db.refresh(block)
    return block


@router.delete(
    "/availability/{block_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove an unavailability window (worker)",
    responses={404: {"description": "Window not found or not yours"}},
)
def delete_availability(block_id: int, worker: WorkerUser, db: DbSession) -> None:
    block = db.get(WorkerAvailabilityBlock, block_id)
    if block is None or block.worker_id != worker.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Window not found")
    db.delete(block)
    db.commit()


# --- My Work ------------------------------------------------------------------


def _my_work_item(app: JobApplication) -> MyWorkItem:
    return MyWorkItem(
        application_id=app.id,
        job_id=app.job_id,
        job_title=app.job_title,
        district=app.district,
        required_skill=app.required_skill,
        source=app.source,
        rate=app.agreed_rate,
        rate_unit=app.rate_unit,
        start_date=app.start_date,
        end_date=app.end_date,
        status=ApplicationStatus(app.status),
    )


def _grouped_work(db, worker: User) -> MyWorkGroups:
    today = india_today()
    hires = list(
        db.scalars(
            select(JobApplication)
            .where(
                JobApplication.worker_id == worker.id,
                JobApplication.status == HIRED,
            )
            .order_by(JobApplication.start_date)
        ).all()
    )
    current, upcoming, completed = [], [], []
    for app in hires:
        if app.end_date <= today:
            completed.append(_my_work_item(app))
        elif app.start_date <= today < app.end_date:
            current.append(_my_work_item(app))
        else:
            upcoming.append(_my_work_item(app))
    return MyWorkGroups(
        current=current,
        upcoming=upcoming,
        completed=completed,
    )


@router.get(
    "/my-work",
    response_model=MyWorkGroups,
    summary="Your current, upcoming, and completed assignments (worker)",
)
def my_work(worker: WorkerUser, db: DbSession) -> MyWorkGroups:
    return _grouped_work(db, worker)


# --- dashboard + earnings -----------------------------------------------------


@router.get(
    "/dashboard",
    response_model=WorkerDashboard,
    summary="Your worker dashboard summary (worker)",
)
def dashboard(worker: WorkerUser, db: DbSession) -> WorkerDashboard:
    today = india_today()
    has_profile = (
        db.scalar(select(func.count()).select_from(WorkerProfile).where(WorkerProfile.user_id == worker.id))
        or 0
    ) > 0

    available_jobs = (
        db.scalar(
            select(func.count())
            .select_from(Job)
            .where(Job.status == "open", Job.end_date > today)
        )
        or 0
    )
    groups = _grouped_work(db, worker)
    pending_invitations = (
        db.scalar(
            select(func.count())
            .select_from(JobApplication)
            .where(JobApplication.worker_id == worker.id, JobApplication.status == INVITED)
        )
        or 0
    )
    pending_applications = (
        db.scalar(
            select(func.count())
            .select_from(JobApplication)
            .where(JobApplication.worker_id == worker.id, JobApplication.status == "applied")
        )
        or 0
    )
    earnings = wages_service.worker_earnings(db, worker)
    unread = (
        db.scalar(
            select(func.count())
            .select_from(Notification)
            .where(Notification.user_id == worker.id, Notification.read_at.is_(None))
        )
        or 0
    )
    return WorkerDashboard(
        worker_id=worker.id,
        has_profile=has_profile,
        available_jobs=available_jobs,
        pending_invitations=pending_invitations,
        pending_applications=pending_applications,
        current_assignments=len(groups.current),
        upcoming_assignments=len(groups.upcoming),
        completed_assignments=len(groups.completed),
        pending_wages=earnings.pending_total,
        received_wages=earnings.received_total,
        unread_notifications=unread,
    )


@router.get(
    "/earnings",
    response_model=WorkerEarnings,
    summary="Your pending/received wages and daily/monthly earnings (worker)",
)
def earnings(worker: WorkerUser, db: DbSession) -> WorkerEarnings:
    summary = wages_service.worker_earnings(db, worker)
    return WorkerEarnings(
        worker_id=summary.worker_id,
        pending_total=summary.pending_total,
        received_total=summary.received_total,
        earned_total=summary.earned_total,
        approved_days=summary.approved_days,
        paid_days=summary.paid_days,
        daily=[
            EarningsBucket(period=b.period, earned=b.earned, received=b.received, days=b.days)
            for b in summary.daily
        ],
        monthly=[
            EarningsBucket(period=b.period, earned=b.earned, received=b.received, days=b.days)
            for b in summary.monthly
        ],
    )


# --- worker support cases -----------------------------------------------------


def _case_read(db, case) -> WorkerCaseRead:
    msgs = case_service.messages_for(db, case.id)
    data = WorkerCaseRead.model_validate(case)
    data.messages = [WorkerCaseMessageRead.model_validate(m) for m in msgs]
    return data


@router.post(
    "/worker-cases",
    response_model=WorkerCaseRead,
    status_code=status.HTTP_201_CREATED,
    summary="Raise a wage/attendance/workplace case on your own assignment (worker)",
    responses={404: {"description": "Application not found or not yours"}},
)
def create_worker_case(payload: WorkerCaseCreate, worker: WorkerUser, db: DbSession):
    case = case_service.create_case(
        db,
        worker,
        application_id=payload.application_id,
        category=payload.category,
        subject=payload.subject,
        body=payload.body,
    )
    db.commit()
    db.refresh(case)
    return _case_read(db, case)


@router.get(
    "/worker-cases",
    response_model=WorkerCasePage,
    summary="Your support cases (worker)",
)
def my_worker_cases(
    worker: WorkerUser,
    db: DbSession,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> WorkerCasePage:
    rows, total = case_service.list_worker_cases(
        db, worker, status_filter=status_filter, limit=limit, offset=offset
    )
    return WorkerCasePage(
        items=[_case_read(db, c) for c in rows], total=total, limit=limit, offset=offset
    )


@router.get(
    "/worker-cases/{case_id}",
    response_model=WorkerCaseRead,
    summary="One of your support cases, with its thread (worker)",
    responses={404: {"description": "Case not found or not yours"}},
)
def read_worker_case(case_id: int, worker: WorkerUser, db: DbSession):
    case = case_service.worker_case(db, case_id, worker)
    return _case_read(db, case)


@router.post(
    "/worker-cases/{case_id}/reply",
    response_model=WorkerCaseRead,
    summary="Reply on your own case (worker)",
    responses={
        404: {"description": "Case not found or not yours"},
        409: {"description": "Case is closed"},
    },
)
def reply_worker_case(
    case_id: int, payload: WorkerCaseReply, worker: WorkerUser, db: DbSession
):
    case = case_service.worker_case(db, case_id, worker)
    case_service.add_worker_reply(db, case, worker, payload.body)
    db.commit()
    db.refresh(case)
    return _case_read(db, case)


# --- support side -------------------------------------------------------------


@support_router.get(
    "/worker-cases",
    response_model=WorkerCasePage,
    summary="Worker case queue (support staff only)",
    responses={403: {"description": "Not a support operator"}},
)
def support_worker_cases(
    operator: SupportOperator,
    db: DbSession,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    category: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> WorkerCasePage:
    rows, total = case_service.list_support_cases(
        db, status_filter=status_filter, category=category, limit=limit, offset=offset
    )
    return WorkerCasePage(
        items=[_case_read(db, c) for c in rows], total=total, limit=limit, offset=offset
    )


@support_router.get(
    "/worker-cases/{case_id}",
    response_model=WorkerCaseRead,
    summary="One worker case, with its thread (support staff only)",
    responses={403: {"description": "Not a support operator"}, 404: {"description": "Not found"}},
)
def support_read_worker_case(case_id: int, operator: SupportOperator, db: DbSession):
    case = case_service.support_case(db, case_id)
    return _case_read(db, case)


@support_router.post(
    "/worker-cases/{case_id}/reply",
    response_model=WorkerCaseRead,
    summary="Reply on a worker case, optionally resolving it (support staff only)",
    responses={403: {"description": "Not a support operator"}, 404: {"description": "Not found"}},
)
def support_reply_worker_case(
    case_id: int,
    payload: WorkerCaseReply,
    operator: SupportOperator,
    db: DbSession,
    resolve: Annotated[bool, Query(description="Mark the case resolved with this reply")] = False,
):
    case = case_service.support_case(db, case_id)
    message = case_service.add_support_reply(db, case, operator, payload.body, resolve=resolve)
    notify_hiring(
        db,
        user_id=case.worker_id,
        kind="worker_case_reply",
        event_key=f"worker_case:{case.id}:support:{message.id}",
        payload={"case_id": case.id, "status": case.status},
    )
    db.commit()
    db.refresh(case)
    return _case_read(db, case)
