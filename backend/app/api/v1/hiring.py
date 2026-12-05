"""Worker profiles and job hiring (Phase 5B).

- Workers keep a profile (district, skills, expected daily rate) and apply to open jobs.
- Farmers and warehouse operators publish jobs and review applicants.
- Hiring checks job capacity **and** worker availability in one transaction with a
  consistent lock order (see ``app/services/hiring.py``).

Visibility follows the existing convention: a job or application the caller may not
see returns 404, never 403.
"""

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import CurrentUser, DbSession, require_any_role, require_roles
from app.core.crops import normalize_district
from app.core.hiring import ApplicationStatus, HireCancelledBy, JobStatus
from app.core.roles import Role
from app.models.hiring import Job, JobApplication, WorkerProfile
from app.models.user import User
from app.schemas.hiring import (
    ApplicationCreate,
    ApplicationPage,
    ApplicationRead,
    JobCreate,
    JobPage,
    JobRead,
    WorkerPage,
    WorkerProfileRead,
    WorkerProfileUpdate,
    WorkerProfileUpsert,
)
from app.services.hiring import (
    cancel_hire,
    hire,
    hired_count,
    reject,
    today_utc,
    withdraw,
)

router = APIRouter(tags=["hiring"])

WorkerUser = Annotated[User, Depends(require_roles(Role.WORKER))]
EmployerUser = Annotated[User, Depends(require_any_role(Role.FARMER, Role.WAREHOUSE_OPERATOR))]


# --- helpers ----------------------------------------------------------------


def _job_or_404(db: Session, job_id: int) -> Job:
    job = db.get(Job, job_id)
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Job not found")
    return job


def _application_or_404(db: Session, application_id: int) -> JobApplication:
    application = db.get(JobApplication, application_id)
    if application is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Application not found")
    return application


def _to_job_read(db: Session, job: Job) -> JobRead:
    filled = hired_count(db, job.id)
    data = JobRead.model_validate(job)
    data.hired_count = filled
    data.remaining_positions = max(0, job.workers_needed - filled)
    return data


# --- worker profile ---------------------------------------------------------


@router.put(
    "/workers/me/profile",
    response_model=WorkerProfileRead,
    summary="Create or replace your worker profile",
    responses={403: {"description": "Account lacks the worker role"}},
)
def upsert_worker_profile(
    payload: WorkerProfileUpsert, worker: WorkerUser, db: DbSession
) -> WorkerProfile:
    profile = db.scalars(
        select(WorkerProfile).where(WorkerProfile.user_id == worker.id)
    ).first()
    if profile is None:
        profile = WorkerProfile(
            user_id=worker.id,
            display_name=payload.display_name,
            district=payload.district,
            skills=payload.skills,
            expected_daily_rate=payload.expected_daily_rate,
            bio=payload.bio,
            is_available=payload.is_available,
        )
        db.add(profile)
    else:
        profile.display_name = payload.display_name
        profile.district = payload.district
        profile.skills = payload.skills
        profile.expected_daily_rate = payload.expected_daily_rate
        profile.bio = payload.bio
        profile.is_available = payload.is_available
    db.commit()
    db.refresh(profile)
    return profile


@router.get(
    "/workers/me/profile",
    response_model=WorkerProfileRead,
    summary="Read your own worker profile",
    responses={404: {"description": "No profile yet"}},
)
def read_my_profile(worker: WorkerUser, db: DbSession) -> WorkerProfile:
    profile = db.scalars(select(WorkerProfile).where(WorkerProfile.user_id == worker.id)).first()
    if profile is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="No worker profile yet")
    return profile


@router.patch(
    "/workers/me/profile",
    response_model=WorkerProfileRead,
    summary="Partially update your worker profile",
)
def update_my_profile(
    payload: WorkerProfileUpdate, worker: WorkerUser, db: DbSession
) -> WorkerProfile:
    profile = db.scalars(select(WorkerProfile).where(WorkerProfile.user_id == worker.id)).first()
    if profile is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="No worker profile yet")
    for field in payload.model_fields_set:
        value = getattr(payload, field)
        if field == "is_available" and value is None:
            continue
        setattr(profile, field, value)
    db.commit()
    db.refresh(profile)
    return profile


@router.get(
    "/workers",
    response_model=WorkerPage,
    summary="Browse worker profiles (employers)",
)
def browse_workers(
    employer: EmployerUser,
    db: DbSession,
    district: Annotated[str | None, Query()] = None,
    skill: Annotated[str | None, Query()] = None,
    min_daily_rate: Annotated[Decimal | None, Query(gt=0, description="Expected wage ≥")] = None,
    max_daily_rate: Annotated[Decimal | None, Query(gt=0, description="Expected wage ≤")] = None,
    available_only: Annotated[bool, Query(description="Only workers marked available")] = True,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> WorkerPage:
    conditions = []
    if available_only:
        conditions.append(WorkerProfile.is_available.is_(True))
    if district:
        conditions.append(WorkerProfile.district == normalize_district(district))
    if skill:
        conditions.append(WorkerProfile.skills.contains([skill.strip().lower()]))
    if min_daily_rate is not None:
        conditions.append(WorkerProfile.expected_daily_rate >= min_daily_rate)
    if max_daily_rate is not None:
        conditions.append(WorkerProfile.expected_daily_rate <= max_daily_rate)
    total = db.scalar(select(func.count()).select_from(WorkerProfile).where(*conditions)) or 0
    items = db.scalars(
        select(WorkerProfile)
        .where(*conditions)
        .order_by(WorkerProfile.expected_daily_rate.asc(), WorkerProfile.id.asc())
        .limit(limit)
        .offset(offset)
    ).all()
    return WorkerPage(items=list(items), total=total, limit=limit, offset=offset)


# --- jobs: employers --------------------------------------------------------


@router.post(
    "/jobs",
    response_model=JobRead,
    status_code=status.HTTP_201_CREATED,
    summary="Publish a job (farmers and warehouse operators)",
    responses={
        403: {"description": "Account lacks the farmer or warehouse_operator role"},
        422: {"description": "Invalid dates, rate, or district"},
    },
)
def create_job(payload: JobCreate, employer: EmployerUser, db: DbSession) -> JobRead:
    if payload.start_date < today_utc():
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, detail="start_date cannot be in the past"
        )
    job = Job(
        employer_id=employer.id,
        title=payload.title,
        description=payload.description,
        district=payload.district,
        required_skill=payload.required_skill,
        start_date=payload.start_date,
        end_date=payload.end_date,
        workers_needed=payload.workers_needed,
        offered_daily_rate=payload.offered_daily_rate,
        status=JobStatus.OPEN.value,
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    return _to_job_read(db, job)


@router.get(
    "/jobs/mine",
    response_model=JobPage,
    summary="List jobs you published (employers)",
)
def my_jobs(
    employer: EmployerUser,
    db: DbSession,
    include_closed: Annotated[bool, Query()] = True,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> JobPage:
    conditions = [Job.employer_id == employer.id]
    if not include_closed:
        conditions.append(Job.status == JobStatus.OPEN.value)
    total = db.scalar(select(func.count()).select_from(Job).where(*conditions)) or 0
    jobs = db.scalars(
        select(Job).where(*conditions).order_by(Job.id.desc()).limit(limit).offset(offset)
    ).all()
    return JobPage(
        items=[_to_job_read(db, j) for j in jobs], total=total, limit=limit, offset=offset
    )


@router.post(
    "/jobs/{job_id}/close",
    response_model=JobRead,
    summary="Close a job: no new applications or hiring, existing hires stay",
    responses={
        404: {"description": "Job not found or not yours"},
        409: {"description": "Job is already closed"},
    },
)
def close_job(job_id: int, employer: EmployerUser, db: DbSession) -> JobRead:
    # Lock the job so a close cannot interleave with a hire decision.
    job = db.scalars(select(Job).where(Job.id == job_id).with_for_update()).first()
    if job is None or job.employer_id != employer.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Job not found")
    if job.status == JobStatus.CLOSED.value:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="Job is already closed")

    job.status = JobStatus.CLOSED.value
    job.closed_at = datetime.now(UTC)
    db.commit()
    db.refresh(job)
    return _to_job_read(db, job)


@router.get(
    "/jobs/{job_id}/applicants",
    response_model=ApplicationPage,
    summary="Review applicants for your job (employers)",
    responses={404: {"description": "Job not found or not yours"}},
)
def job_applicants(
    job_id: int,
    employer: EmployerUser,
    db: DbSession,
    status_filter: Annotated[ApplicationStatus | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ApplicationPage:
    job = _job_or_404(db, job_id)
    if job.employer_id != employer.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Job not found")

    conditions = [JobApplication.job_id == job.id]
    if status_filter:
        conditions.append(JobApplication.status == status_filter.value)
    total = db.scalar(select(func.count()).select_from(JobApplication).where(*conditions)) or 0
    items = db.scalars(
        select(JobApplication)
        .where(*conditions)
        .order_by(JobApplication.id.asc())
        .limit(limit)
        .offset(offset)
    ).all()
    return ApplicationPage(items=list(items), total=total, limit=limit, offset=offset)


# --- jobs: workers ----------------------------------------------------------


@router.get(
    "/jobs",
    response_model=JobPage,
    summary="Search open jobs by district and skill (workers)",
    responses={403: {"description": "Account lacks the worker role"}},
)
def search_jobs(
    worker: WorkerUser,
    db: DbSession,
    district: Annotated[str | None, Query()] = None,
    skill: Annotated[str | None, Query()] = None,
    category: Annotated[
        str | None,
        Query(description="Work category (sowing/harvesting/irrigation/planting/…) — maps to skill"),
    ] = None,
    available_from: Annotated[date | None, Query(description="Jobs still running on/after this day")] = None,
    available_to: Annotated[date | None, Query(description="Jobs starting on/before this day")] = None,
    min_daily_rate: Annotated[Decimal | None, Query(gt=0, description="Offered wage ≥")] = None,
    max_daily_rate: Annotated[Decimal | None, Query(gt=0, description="Offered wage ≤")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> JobPage:
    conditions = [Job.status == JobStatus.OPEN.value]
    if district:
        conditions.append(Job.district == normalize_district(district))
    if skill:
        conditions.append(Job.required_skill == skill.strip().lower())
    if category:
        # A category is the same slug vocabulary as a skill (sowing, harvesting, …).
        conditions.append(Job.required_skill == category.strip().lower())
    # Half-open window overlap: the job must end after ``available_from`` and start before
    # ``available_to`` (an exact day still matches, because the comparison is strict).
    if available_from is not None:
        conditions.append(Job.end_date > available_from)
    if available_to is not None:
        conditions.append(Job.start_date < available_to)
    if min_daily_rate is not None:
        conditions.append(Job.offered_daily_rate >= min_daily_rate)
    if max_daily_rate is not None:
        conditions.append(Job.offered_daily_rate <= max_daily_rate)
    total = db.scalar(select(func.count()).select_from(Job).where(*conditions)) or 0
    jobs = db.scalars(
        select(Job)
        .where(*conditions)
        .order_by(Job.start_date.asc(), Job.id.asc())
        .limit(limit)
        .offset(offset)
    ).all()
    return JobPage(
        items=[_to_job_read(db, j) for j in jobs], total=total, limit=limit, offset=offset
    )


@router.get(
    "/jobs/{job_id}",
    response_model=JobRead,
    summary="Read one open job (workers)",
    responses={404: {"description": "Job not found or not open"}},
)
def read_job(job_id: int, worker: WorkerUser, db: DbSession) -> JobRead:
    job = _job_or_404(db, job_id)
    if job.status != JobStatus.OPEN.value:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Job not found")
    return _to_job_read(db, job)


@router.post(
    "/jobs/{job_id}/applications",
    response_model=ApplicationRead,
    status_code=status.HTTP_201_CREATED,
    summary="Apply to a job (workers)",
    responses={
        404: {"description": "Job not found or closed"},
        409: {"description": "Already applied to this job"},
    },
)
def apply_to_job(
    job_id: int, payload: ApplicationCreate, worker: WorkerUser, db: DbSession
) -> JobApplication:
    job = _job_or_404(db, job_id)
    if job.status != JobStatus.OPEN.value:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="Job is closed")

    if job.end_date <= today_utc():
        raise HTTPException(status.HTTP_409_CONFLICT, detail="This job has already finished")

    existing = db.scalars(
        select(JobApplication).where(
            JobApplication.job_id == job.id, JobApplication.worker_id == worker.id
        )
    ).first()
    if existing is not None:
        # Only an **active** claim blocks a new application. A withdrawn/rejected one is
        # revived here so the worker can re-apply, without creating a second row (the
        # partial unique index over active statuses would still allow it, but reviving keeps
        # one row per (job, worker) and preserves the original message history meaning).
        if existing.status in (
            ApplicationStatus.APPLIED.value,
            ApplicationStatus.INVITED.value,
            ApplicationStatus.HIRED.value,
        ):
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                detail=f"You already have an active claim on this job (status: '{existing.status}')",
            )
        existing.status = ApplicationStatus.APPLIED.value
        existing.source = "application"
        existing.invited_by = None
        existing.message = payload.message
        existing.decided_at = None
        existing.cancelled_at = None
        existing.cancelled_by = None
        existing.agreed_rate = job.offered_daily_rate
        existing.rate_unit = "daily"
        existing.offered_daily_rate = job.offered_daily_rate
        existing.start_date = job.start_date
        existing.end_date = job.end_date
        existing.job_title = job.title
        existing.district = job.district
        existing.required_skill = job.required_skill
        db.commit()
        db.refresh(existing)
        return existing

    application = JobApplication(
        job_id=job.id,
        worker_id=worker.id,
        # Snapshot the terms being applied for.
        offered_daily_rate=job.offered_daily_rate,
        agreed_rate=job.offered_daily_rate,
        rate_unit="daily",
        start_date=job.start_date,
        end_date=job.end_date,
        job_title=job.title,
        district=job.district,
        required_skill=job.required_skill,
        source="application",
        status=ApplicationStatus.APPLIED.value,
        message=payload.message,
    )
    db.add(application)
    try:
        db.commit()
    except IntegrityError:
        # The UNIQUE (job_id, worker_id) constraint is the real guard against races.
        db.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT, detail="You have already applied to this job"
        ) from None
    db.refresh(application)
    return application


@router.get(
    "/applications/mine",
    response_model=ApplicationPage,
    summary="Your own applications and their status",
)
def my_applications(
    worker: WorkerUser,
    db: DbSession,
    status_filter: Annotated[ApplicationStatus | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ApplicationPage:
    conditions = [JobApplication.worker_id == worker.id]
    if status_filter:
        conditions.append(JobApplication.status == status_filter.value)
    total = db.scalar(select(func.count()).select_from(JobApplication).where(*conditions)) or 0
    items = db.scalars(
        select(JobApplication)
        .where(*conditions)
        .order_by(JobApplication.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return ApplicationPage(items=list(items), total=total, limit=limit, offset=offset)


# --- application decisions --------------------------------------------------


def _employer_application(db: Session, application_id: int, employer: User) -> tuple[JobApplication, Job]:
    """Load an application and its job, or 404.

    No row lock here: hiring locks in strict order (user rows first, then the job) *after*
    validating state, so a pre-lock ordering on ``job_applications`` cannot deadlock
    against it.
    """
    application = db.get(JobApplication, application_id)
    if application is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Application not found")
    job = db.get(Job, application.job_id)
    if job is None or job.employer_id != employer.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Application not found")
    return application, job


@router.post(
    "/applications/{application_id}/hire",
    response_model=ApplicationRead,
    summary="Hire an applicant (job owner only)",
    responses={
        404: {"description": "Application not found or not on your job"},
        409: {"description": "No positions left, job closed, or worker already booked"},
    },
)
def hire_applicant(
    application_id: int, employer: EmployerUser, db: DbSession
) -> JobApplication:
    application, job = _employer_application(db, application_id, employer)
    # On any conflict the exception propagates and the request is rolled back, so no
    # partial hire can be committed.
    hire(db, application, employer, job)
    db.commit()
    db.refresh(application)
    return application


@router.post(
    "/applications/{application_id}/reject",
    response_model=ApplicationRead,
    summary="Reject an applicant (job owner only)",
    responses={404: {"description": "Application not found or not on your job"}},
)
def reject_applicant(
    application_id: int, employer: EmployerUser, db: DbSession
) -> JobApplication:
    application, _job = _employer_application(db, application_id, employer)
    reject(db, application)
    db.commit()
    db.refresh(application)
    return application


@router.post(
    "/applications/{application_id}/withdraw",
    response_model=ApplicationRead,
    summary="Withdraw a pending application (the worker who applied)",
    responses={
        404: {"description": "Application not found or not yours"},
        409: {"description": "Already withdrawn, or you are hired (cancel the hire instead)"},
    },
)
def withdraw_application(
    application_id: int, worker: WorkerUser, db: DbSession
) -> JobApplication:
    application = db.scalars(
        select(JobApplication).where(JobApplication.id == application_id).with_for_update()
    ).first()
    if application is None or application.worker_id != worker.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Application not found")
    withdraw(db, application, worker)
    db.commit()
    db.refresh(application)
    return application


@router.post(
    "/applications/{application_id}/cancel-hire",
    response_model=ApplicationRead,
    summary="Cancel a hire before the start date (employer or hired worker)",
    responses={
        404: {"description": "Application not found or not visible to the caller"},
        409: {"description": "Not an active hire, already started, or already cancelled"},
    },
)
def cancel_hire_endpoint(
    application_id: int, current_user: CurrentUser, db: DbSession
) -> JobApplication:
    application = _application_or_404(db, application_id)
    job = db.get(Job, application.job_id)
    if job is None:  # pragma: no cover
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Application not found")

    if job.employer_id == current_user.id:
        cancelled_by = HireCancelledBy.EMPLOYER
    elif application.worker_id == current_user.id:
        cancelled_by = HireCancelledBy.WORKER
    else:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Application not found")

    cancel_hire(db, application, current_user, cancelled_by)
    db.commit()
    db.refresh(application)
    return application


@router.get(
    "/applications/{application_id}",
    response_model=ApplicationRead,
    summary="Read one application (worker or job owner)",
    responses={404: {"description": "Application not found or not visible to the caller"}},
)
def read_application(
    application_id: int, current_user: CurrentUser, db: DbSession
) -> JobApplication:
    application = _application_or_404(db, application_id)
    job = db.get(Job, application.job_id)
    if application.worker_id != current_user.id and (
        job is None or job.employer_id != current_user.id
    ):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Application not found")
    return application


# --- employer overview ------------------------------------------------------


@router.get(
    "/jobs/{job_id}/hires",
    response_model=ApplicationPage,
    summary="Active hires for your job (job owner only)",
    responses={404: {"description": "Job not found or not yours"}},
)
def job_hires(job_id: int, employer: EmployerUser, db: DbSession) -> ApplicationPage:
    job = _job_or_404(db, job_id)
    if job.employer_id != employer.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Job not found")
    items = db.scalars(
        select(JobApplication)
        .where(
            JobApplication.job_id == job.id,
            JobApplication.status == ApplicationStatus.HIRED.value,
        )
        .order_by(JobApplication.id.asc())
    ).all()
    return ApplicationPage(items=list(items), total=len(items), limit=len(items), offset=0)

