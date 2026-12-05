"""Worker wage tracking on approved attendance (Phase 30).

| `GET`  | `/api/v1/hiring/jobs/{job_id}/wages`                  | job owner — every hired worker's earned/paid/pending |
| `GET`  | `/api/v1/hiring/jobs/{job_id}/wages/me`               | worker — their own earned/paid/pending for the job |
| `POST` | `/api/v1/hiring/attendance/{attendance_id}/payment`   | job owner — pay one approved workday |
| `GET`  | `/api/v1/hiring/attendance/{attendance_id}/payment`   | owner or the worker — the payment record |

Amounts are calculated **on the server** from the daily rate snapshotted when the worker
was hired; the request carries only the method and an optional reference. One payment per
attendance day: an identical retry returns the original, a different one is a 409.

Access reuses the existing rules — ``job.employer_id`` for the owner, the worker's own
application for the worker — and anything else is a 404, never a 403.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select

from app.api.deps import CurrentUser, DbSession, require_any_role, require_roles
from app.core.roles import Role
from app.models.attendance import WorkerAttendance
from app.models.hiring import Job, JobApplication
from app.models.user import User
from app.schemas.wages import (
    WagePaymentCreate,
    WagePaymentRead,
    WageSummaryRead,
    WorkerWageRow,
)
from app.services import wages as service
from app.services.notifications import notify_hiring

router = APIRouter(prefix="/hiring", tags=["hiring"])

WorkerUser = Annotated[User, Depends(require_roles(Role.WORKER))]
EmployerUser = Annotated[User, Depends(require_any_role(Role.FARMER, Role.WAREHOUSE_OPERATOR))]


def _summary(db, job_id: int, application: JobApplication) -> WageSummaryRead:
    s = service.wage_summary(db, job_id=job_id, application=application)
    return WageSummaryRead(
        job_id=s.job_id,
        worker_id=s.worker_id,
        daily_rate=s.daily_rate,
        rate_unit=service.rate_unit(application),
        approved_days=s.approved_days,
        earned=s.earned,
        paid=s.paid,
        pending=s.pending,
        approved_workdays=[d.isoformat() for d in service.approved_workdays(db, application.id)],
    )


@router.get(
    "/jobs/{job_id}/wages",
    response_model=list[WorkerWageRow],
    summary="Earned, paid and pending wages for every worker on a job (owner)",
    responses={404: {"description": "Job not found, or not yours"}},
)
def job_wages(job_id: int, owner: EmployerUser, db: DbSession) -> list[WorkerWageRow]:
    job = service.owned_job(db, job_id, owner)
    applications = db.scalars(
        select(JobApplication).where(
            JobApplication.job_id == job.id, JobApplication.status == "hired"
        )
    ).all()
    rows: list[WorkerWageRow] = []
    for application in applications:
        worker = db.get(User, application.worker_id)
        rows.append(
            WorkerWageRow(
                worker_id=application.worker_id,
                worker_name=worker.name if worker else "",
                application_id=application.id,
                summary=_summary(db, job.id, application),
            )
        )
    return rows


@router.get(
    "/jobs/{job_id}/wages/me",
    response_model=WageSummaryRead,
    summary="Your own earned, paid and pending wages for a job (worker)",
    responses={404: {"description": "You have no application on this job"}},
)
def my_wages(job_id: int, worker: WorkerUser, db: DbSession) -> WageSummaryRead:
    application = service.worker_self_application(db, job_id, worker)
    return _summary(db, job_id, application)


@router.post(
    "/attendance/{attendance_id}/payment",
    response_model=WagePaymentRead,
    status_code=status.HTTP_201_CREATED,
    summary="Record payment for one approved workday (job owner)",
    responses={
        200: {"description": "Identical retry; the original payment is returned"},
        404: {"description": "Attendance record not found, or not on a job you own"},
        409: {
            "description": (
                "Workday not approved, or already paid with different details"
            )
        },
    },
)
def record_payment(
    attendance_id: int,
    payload: WagePaymentCreate,
    owner: EmployerUser,
    db: DbSession,
    response: Response,
) -> WagePaymentRead:
    """The amount is derived server-side; ``payload`` supplies only method and reference."""
    payment, created = service.record_payment(
        db,
        owner,
        attendance_id=attendance_id,
        method=payload.method,
        reference=payload.reference,
    )
    if created:
        notify_hiring(
            db,
            user_id=payment.worker_id,
            kind="wage_paid",
            event_key=f"wage:{payment.id}:paid",
            payload={
                "payment_id": payment.id,
                "attendance_id": attendance_id,
                "job_id": payment.job_id,
                "amount": str(payment.amount),
            },
        )
    db.commit()
    db.refresh(payment)
    if not created:
        response.status_code = status.HTTP_200_OK
    return payment


@router.get(
    "/attendance/{attendance_id}/payment",
    response_model=WagePaymentRead,
    summary="The payment for one workday (job owner or the worker)",
    responses={404: {"description": "No payment, or the caller may not see it"}},
)
def read_payment(attendance_id: int, current_user: CurrentUser, db: DbSession) -> WagePaymentRead:
    attendance = db.get(WorkerAttendance, attendance_id)
    if attendance is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Payment not found")
    job = db.get(Job, attendance.job_id)
    # The owner of the job, or the worker the day belongs to. Anyone else gets a 404.
    is_owner = job is not None and job.employer_id == current_user.id
    is_worker = attendance.worker_id == current_user.id
    if not (is_owner or is_worker):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Payment not found")

    payment = service.payment_for_attendance(db, attendance.id)
    if payment is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Payment not found")
    return payment
