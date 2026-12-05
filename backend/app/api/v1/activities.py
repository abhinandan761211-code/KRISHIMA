"""Crop calendar and farm activities (Phase 14).

| Method | Path | Who |
| --- | --- | --- |
| `GET` | `/api/v1/activities` | farmer — calendar views (`?view=`, `?farm_id=`, `?cycle_id=`) |
| `POST` | `/api/v1/activities` | farmer — schedule on **their own** crop cycle |
| `PATCH` | `/api/v1/activities/{id}` | owning farmer — reschedule |
| `POST` | `/api/v1/activities/{id}/complete` | owning farmer (idempotent) |
| `POST` | `/api/v1/activities/{id}/cancel` | owning farmer (idempotent) |
| `GET` | `/api/v1/crop-cycles/{id}/history` | owning farmer — the crop's activity history |

Views are calculated against the **India calendar date** (returned as ``today`` on every
page, so the client never has to guess the timezone). Every route reuses the farmer role
check and scopes by ``farmer_id``: another farmer's activity is a 404.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import select

from app.api.deps import DbSession, require_roles
from app.core.activity import india_today
from app.core.roles import Role
from app.models.activity import CropActivity
from app.models.order import Order
from app.models.user import User
from app.schemas.activity import (
    ActivityComplete,
    ActivityCreate,
    ActivityPage,
    ActivityRead,
    ActivityReschedule,
    PendingSale,
    TodayDashboard,
)
from app.services import activities as service
from app.services.farms import get_cycle
from app.services.presentation import next_action_for

router = APIRouter(tags=["activities"])

FarmerUser = Annotated[User, Depends(require_roles(Role.FARMER))]


def _to_read(db: DbSession, activity: CropActivity, *, today=None) -> ActivityRead:
    from app.core.activity import bucket_for
    from app.models.farm import CropCycle, Farm

    cycle = db.get(CropCycle, activity.cycle_id)
    farm = db.get(Farm, activity.farm_id)
    day = today or india_today()
    data = ActivityRead.model_validate(activity)
    data.farm_name = farm.name if farm else None
    data.crop = cycle.crop if cycle else None
    data.variety = cycle.variety if cycle else None
    data.bucket = bucket_for(activity.planned_date, activity.status, today=day)
    return data


@router.get(
    "/activities/dashboard",
    response_model=TodayDashboard,
    summary="Aaj ka kaam: today + overdue tasks, next 7 days, and sales awaiting action (farmer)",
    responses={403: {"description": "Account lacks the farmer role"}},
)
def today_dashboard(farmer: FarmerUser, db: DbSession) -> TodayDashboard:
    """The farmer's home screen in one round trip, bucketed by the **India calendar date**.

    Task sections hold only ``planned`` activities, so a task completed earlier (before a
    refresh) never reappears. Pending sales are the farmer's own incoming orders that still
    carry a farmer action, each naming the order screen it opens.
    """
    today = india_today()
    grouped = service.dashboard_activities(db, farmer, today=today)
    today_items = grouped["today"]
    upcoming_items = grouped["upcoming"]
    pending_sales = _pending_sales(db, farmer)
    return TodayDashboard(
        today=today,
        today_items=[_to_read(db, a, today=today) for a in today_items],
        upcoming_items=[_to_read(db, a, today=today) for a in upcoming_items],
        pending_sales=pending_sales,
        counts={
            "today": len(today_items),
            "overdue": sum(
                1 for a in today_items if a.planned_date < today
            ),
            "upcoming": len(upcoming_items),
            "pending_sales": len(pending_sales),
        },
    )


def _pending_sales(db: DbSession, farmer: User) -> list[PendingSale]:
    """Incoming orders the farmer must act on (confirm / assign a transporter).

    Uses the same ``next_action`` derivation every order list uses, so a row here always
    opens an order whose one next step is the farmer's. Only ``requested`` and
    ``confirmed`` orders can carry such an action, so they are the only ones loaded.
    """
    orders = db.scalars(
        select(Order)
        .where(
            Order.farmer_id == farmer.id,
            Order.status.in_(("requested", "confirmed")),
        )
        .order_by(Order.id.desc())
        .limit(50)
    ).all()
    if not orders:
        return []

    # Shipments for the whole set in one query, never one per order.
    from app.models.order import Shipment

    shipments = {
        s.order_id: s
        for s in db.scalars(
            select(Shipment).where(Shipment.order_id.in_([o.id for o in orders]))
        )
    }
    sales: list[PendingSale] = []
    for order in orders:
        action = next_action_for(order, shipments.get(order.id), "farmer")
        if action not in ("confirm", "assign_transporter"):
            continue
        sales.append(
            PendingSale(
                order_id=order.id,
                crop=order.crop,
                quantity_kg=str(order.quantity_kg),
                total_amount=str(order.total_amount),
                buyer_id=order.buyer_id,
                status=order.status,
                next_action=action,
            )
        )
    return sales


@router.get(
    "/activities",
    response_model=ActivityPage,
    summary="The crop calendar: today, upcoming, overdue or completed (farmer)",
    responses={
        403: {"description": "Account lacks the farmer role"},
        404: {"description": "The farm or cycle filter is not yours"},
    },
)
def list_activities(
    farmer: FarmerUser,
    db: DbSession,
    view: Annotated[str, Query(pattern="^(today|upcoming|overdue|completed|all)$")] = "today",
    farm_id: Annotated[int | None, Query(gt=0)] = None,
    cycle_id: Annotated[int | None, Query(gt=0)] = None,
) -> ActivityPage:
    # Filters must be the caller's own records, or the filter would confirm ids.
    if farm_id is not None and not any(f.id == farm_id for f in _own_farms(db, farmer)):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Farm not found")
    if cycle_id is not None:
        get_cycle(db, cycle_id, farmer)  # 404 if not yours

    today = india_today()
    items = service.list_activities(db, farmer, view=view, farm_id=farm_id, cycle_id=cycle_id, today=today)
    return ActivityPage(
        items=[_to_read(db, a, today=today) for a in items],
        total=len(items),
        view=view,  # type: ignore[arg-type]
        today=today,
        counts=service.view_counts(db, farmer, today=today),
    )


def _own_farms(db: DbSession, farmer: User):
    from app.services.farms import list_farms

    return list_farms(db, farmer)


@router.post(
    "/activities",
    response_model=ActivityRead,
    status_code=status.HTTP_201_CREATED,
    summary="Schedule an activity on your crop cycle",
    responses={
        404: {"description": "Crop cycle not found or not yours"},
        409: {"description": "The cycle is harvested (only 'other' activities allowed)"},
        422: {"description": "Unknown type or an impossible date"},
    },
)
def create_activity(payload: ActivityCreate, farmer: FarmerUser, db: DbSession) -> ActivityRead:
    activity = service.create_activity(
        db,
        farmer,
        cycle_id=payload.cycle_id,
        activity_type=payload.activity_type,
        planned_date=payload.planned_date,
        notes=payload.notes,
    )
    db.commit()
    db.refresh(activity)
    return _to_read(db, activity)


@router.patch(
    "/activities/{activity_id}",
    response_model=ActivityRead,
    summary="Reschedule a planned activity (owning farmer)",
    responses={
        404: {"description": "Activity not found or not yours"},
        409: {"description": "Completed or cancelled activities cannot be rescheduled"},
    },
)
def reschedule(
    activity_id: int, payload: ActivityReschedule, farmer: FarmerUser, db: DbSession
) -> ActivityRead:
    activity = service.lock_activity(db, activity_id, farmer)
    service.reschedule_activity(db, activity, planned_date=payload.planned_date)
    db.commit()
    db.refresh(activity)
    return _to_read(db, activity)


@router.post(
    "/activities/{activity_id}/complete",
    response_model=ActivityRead,
    status_code=status.HTTP_200_OK,
    summary="Mark an activity done (idempotent: repeat taps keep one record)",
    responses={
        201: {"description": "First completion: the new record with its actual date"},
        404: {"description": "Activity not found or not yours"},
        409: {"description": "A cancelled activity cannot be completed"},
    },
)
def complete(
    activity_id: int,
    payload: ActivityComplete,
    farmer: FarmerUser,
    db: DbSession,
    response: Response,
) -> ActivityRead:
    activity = service.lock_activity(db, activity_id, farmer)
    done, changed = service.complete_activity(
        db, activity, actual_date=payload.actual_date, completion_note=payload.completion_note
    )
    db.commit()
    db.refresh(done)
    response.status_code = status.HTTP_201_CREATED if changed else status.HTTP_200_OK
    return _to_read(db, done)


@router.post(
    "/activities/{activity_id}/cancel",
    response_model=ActivityRead,
    summary="Cancel a planned activity (owning farmer; idempotent)",
    responses={
        404: {"description": "Activity not found or not yours"},
        409: {"description": "A completed activity cannot be cancelled"},
    },
)
def cancel(activity_id: int, farmer: FarmerUser, db: DbSession) -> ActivityRead:
    activity = service.lock_activity(db, activity_id, farmer)
    service.cancel_activity(db, activity)
    db.commit()
    db.refresh(activity)
    return _to_read(db, activity)


@router.get(
    "/crop-cycles/{cycle_id}/history",
    response_model=ActivityPage,
    summary="Every activity on a crop cycle (the crop's history)",
    responses={404: {"description": "Crop cycle not found or not yours"}},
)
def history(cycle_id: int, farmer: FarmerUser, db: DbSession) -> ActivityPage:
    today = india_today()
    items = service.cycle_history(db, farmer, cycle_id)
    return ActivityPage(
        items=[_to_read(db, a, today=today) for a in items],
        total=len(items),
        view="all",
        today=today,
        counts=service.view_counts(db, farmer, today=today),
    )
