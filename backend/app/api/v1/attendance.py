"""Worker attendance on hired applications (Phase 29).

| `POST`   | `/api/v1/hiring/jobs/{job_id}/attendance/check-in`      | worker — check in for today |
| `POST`   | `/api/v1/hiring/jobs/{job_id}/attendance/check-out`     | worker — check out today    |
| `GET`    | `/api/v1/hiring/jobs/{job_id}/attendance`               | job owner — the job's records |
| `POST`   | `/api/v1/hiring/attendance/{attendance_id}/approve`     | job owner — approve a completed day |
| `GET`    | `/api/v1/hiring/attendance/mine`                        | worker — own records + status |

The workday is the **Asia/Kolkata** calendar date; check-in and check-out are stored in
**UTC**. Repeats are safe: a second check-in or check-out returns the original record with
its original timestamps. Access reuses the existing rules — the Worker role gate for
check-in/out, and ``job.employer_id`` ownership for viewing and approving — and anything
not yours is a 404, never a 403.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from app.api.deps import DbSession, require_any_role, require_roles
from app.core.roles import Role
from app.models.user import User
from app.schemas.attendance import AttendancePage, AttendanceRead
from app.services import attendance as service
from app.services.notifications import notify_hiring

router = APIRouter(prefix="/hiring", tags=["hiring"])

WorkerUser = Annotated[User, Depends(require_roles(Role.WORKER))]


def _job_owner(db, job_id: int, owner: User):
    job = service.get_job(db, job_id)
    if job.employer_id != owner.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Job not found")
    return job


@router.post(
    "/jobs/{job_id}/attendance/check-in",
    response_model=AttendanceRead,
    status_code=status.HTTP_201_CREATED,
    summary="Check in for today's workday (hired worker)",
    responses={
        200: {"description": "Already checked in today; original record returned unchanged"},
        403: {"description": "Account lacks the worker role"},
        404: {"description": "No application by this worker on the job"},
        409: {"description": "Not hired, or today is outside the job's schedule"},
    },
)
def check_in(job_id: int, worker: WorkerUser, db: DbSession, response: Response) -> AttendanceRead:
    """201 on a new record; 200 when today's check-in already exists (unchanged)."""
    record, created = service.check_in(db, worker, job_id=job_id)
    db.commit()
    db.refresh(record)
    if not created:
        response.status_code = status.HTTP_200_OK
    return record


@router.post(
    "/jobs/{job_id}/attendance/check-out",
    response_model=AttendanceRead,
    summary="Check out of today's workday (hired worker)",
    responses={
        409: {"description": "No check-in today, or today is outside the job's schedule"},
        404: {"description": "No application by this worker on the job"},
    },
)
def check_out(job_id: int, worker: WorkerUser, db: DbSession) -> AttendanceRead:
    record, _closed = service.check_out(db, worker, job_id=job_id)
    db.commit()
    db.refresh(record)
    return record


@router.get(
    "/jobs/{job_id}/attendance",
    response_model=AttendancePage,
    summary="Attendance for a job you own (farmer or warehouse operator)",
    responses={404: {"description": "Job not found, or not yours"}},
)
def job_attendance(
    job_id: int,
    current_user: Annotated[User, Depends(require_any_role(Role.FARMER, Role.WAREHOUSE_OPERATOR))],
    db: DbSession,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> AttendancePage:
    _job_owner(db, job_id, current_user)
    items = service.list_for_job(db, job_id)
    window = items[offset : offset + limit]
    return AttendancePage(
        items=[AttendanceRead.model_validate(r) for r in window], total=len(items)
    )


@router.post(
    "/attendance/{attendance_id}/approve",
    response_model=AttendanceRead,
    summary="Approve a completed workday (job owner)",
    responses={
        404: {"description": "Record not found, or not on a job you own"},
        409: {"description": "The workday is not complete (no check-out yet)"},
    },
)
def approve(
    attendance_id: int,
    current_user: Annotated[User, Depends(require_any_role(Role.FARMER, Role.WAREHOUSE_OPERATOR))],
    db: DbSession,
) -> AttendanceRead:
    record, _changed = service.approve(db, current_user, attendance_id=attendance_id)
    if _changed:
        notify_hiring(
            db,
            user_id=record.worker_id,
            kind="attendance_approved",
            event_key=f"attendance:{record.id}:approved",
            payload={
                "attendance_id": record.id,
                "job_id": record.job_id,
                "workday": record.workday.isoformat(),
            },
        )
    db.commit()
    db.refresh(record)
    return record


@router.get(
    "/attendance/mine",
    response_model=AttendancePage,
    summary="Your own attendance records and approval status (worker)",
)
def my_attendance(
    worker: WorkerUser,
    db: DbSession,
    job_id: Annotated[int | None, Query(gt=0)] = None,
) -> AttendancePage:
    items = service.list_for_worker(db, worker, job_id=job_id)
    return AttendancePage(items=[AttendanceRead.model_validate(r) for r in items], total=len(items))
