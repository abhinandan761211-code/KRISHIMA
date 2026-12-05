"""Work history and ratings after a completed hire (Find Workers).

| Method | Path | Who |
| --- | --- | --- |
| `GET`  | `/hiring/work-history` | worker — own hires; employer — hires on own jobs |
| `POST` | `/hiring/applications/{id}/rating` | a participant — rate the other side after the work ends |
| `GET`  | `/hiring/applications/{id}/rating` | either participant — the rating left on this hire (own + theirs) |
| `GET`  | `/users/{id}/ratings` | any signed-in account — a user's received ratings + average |

History is **scoped**: a worker only ever sees their own applications, an employer only the
applications on their own jobs, and a rating may be left only once the hire's work has
finished. Anything else is a 404, never a 403.
"""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from app.api.deps import CurrentUser, DbSession, require_any_role, require_roles
from app.core.activity import india_today
from app.core.roles import Role
from app.models.hiring import Job, JobApplication
from app.models.user import User
from app.schemas.worker_extras import (
    WorkerRatingCreate,
    WorkerRatingRead,
    WorkerRatingSummary,
    WorkHistoryItem,
)
from app.services import worker_ratings as service
from app.models.worker_rating import WorkerRating

router = APIRouter(tags=["hiring"])

WorkerUser = Annotated[User, Depends(require_roles(Role.WORKER))]
EmployerUser = Annotated[User, Depends(require_any_role(Role.FARMER, Role.WAREHOUSE_OPERATOR))]


def _can_rate(job: Job, application: JobApplication, viewer: User, today: date) -> bool:
    if application.status != "hired" or today < job.end_date:
        return False
    return viewer.id in (job.employer_id, application.worker_id)


def _history(read: list[JobApplication], db: DbSession, viewer: User, today: date) -> list[WorkHistoryItem]:
    jobs = {
        j.id: j
        for j in db.query(Job).filter(Job.id.in_({a.job_id for a in read})).all()
    }
    items: list[WorkHistoryItem] = []
    for app in read:
        job = jobs.get(app.job_id)
        if job is None:  # pragma: no cover - FK guarantees it
            continue
        items.append(
            WorkHistoryItem(
                application_id=app.id,
                job_id=app.job_id,
                job_title=app.job_title,
                district=app.district,
                required_skill=app.required_skill,
                status=app.status,
                start_date=app.start_date.isoformat(),
                end_date=app.end_date.isoformat(),
                offered_daily_rate=app.offered_daily_rate,
                can_rate=_can_rate(job, app, viewer, today),
            )
        )
    return items


@router.get(
    "/hiring/work-history",
    response_model=list[WorkHistoryItem],
    summary="Your work history (worker) or hires on your jobs (employer)",
    responses={403: {"description": "Account holds neither the worker nor employer role"}},
)
def work_history(
    current_user: Annotated[
        User, Depends(require_any_role(Role.WORKER, Role.FARMER, Role.WAREHOUSE_OPERATOR))
    ],
    db: DbSession,
    as_role: Annotated[
        str | None,
        Query(pattern="^(worker|employer)$", description="Which side to read as"),
    ] = None,
) -> list[WorkHistoryItem]:
    today = india_today()
    if as_role == "worker" and not current_user.has_role(Role.WORKER):
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="The worker view needs the worker role")
    if as_role == "employer" and not (
        current_user.has_role(Role.FARMER) or current_user.has_role(Role.WAREHOUSE_OPERATOR)
    ):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, detail="The employer view needs the farmer or warehouse role"
        )
    if as_role == "worker":
        read = service.worker_history(db, current_user)
    elif as_role == "employer":
        read = service.employer_history(db, current_user)
    elif current_user.has_role(Role.WORKER):
        read = service.worker_history(db, current_user)
    else:
        read = service.employer_history(db, current_user)
    return _history(read, db, current_user, today)


@router.post(
    "/hiring/applications/{application_id}/rating",
    response_model=WorkerRatingRead,
    status_code=status.HTTP_201_CREATED,
    summary="Rate the other party after the hire's work has finished",
    responses={
        200: {"description": "Identical retry — the existing rating is returned"},
        404: {"description": "Hire not found, or you are not a participant"},
        409: {"description": "Not a hired application, work not finished, or already rated"},
        422: {"description": "Score outside 1–5"},
    },
)
def rate_hire(
    application_id: int,
    payload: WorkerRatingCreate,
    current_user: CurrentUser,
    db: DbSession,
    response: Response,
) -> WorkerRatingRead:
    rating, created = service.rate(
        db,
        current_user,
        application_id=application_id,
        score=payload.score,
        comment=payload.comment,
    )
    db.commit()
    db.refresh(rating)
    if not created:
        response.status_code = status.HTTP_200_OK
    return WorkerRatingRead.model_validate(rating)


@router.get(
    "/hiring/applications/{application_id}/rating",
    response_model=list[WorkerRatingRead],
    summary="Ratings left on one hire (either participant)",
    responses={404: {"description": "Hire not found, or you are not a participant"}},
)
def hire_ratings(
    application_id: int, current_user: CurrentUser, db: DbSession
) -> list[WorkerRatingRead]:
    application = db.get(JobApplication, application_id)
    if application is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Application not found")
    job = db.get(Job, application.job_id)
    if job is None or current_user.id not in (application.worker_id, job.employer_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Application not found")
    ratings = db.query(WorkerRating).filter(
        WorkerRating.application_id == application_id
    ).all()
    return [WorkerRatingRead.model_validate(r) for r in ratings]


@router.get(
    "/users/{user_id}/ratings",
    summary="A user's received ratings and average (any signed-in account)",
    responses={404: {"description": "User not found"}},
)
def user_ratings(
    user_id: int, current_user: CurrentUser, db: DbSession
) -> dict:
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="User not found")
    ratings = service.ratings_for_user(db, user_id)
    summary = WorkerRatingSummary(user_id=user_id, **service.rating_summary(db, user_id))
    return {
        "user_id": user_id,
        "summary": summary.model_dump(),
        "items": [WorkerRatingRead.model_validate(r).model_dump(mode="json") for r in ratings],
    }
