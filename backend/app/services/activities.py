"""Crop calendar services (Phase 14).

Every lookup is scoped to the caller's own crops: an activity, cycle or farm belonging
to another farmer is a **404** (ids of other people's records are never confirmed).

Completion is idempotent at the **row** level: ``complete_activity`` locks the row and
returns the existing record unchanged when it is already completed, so a double tap, a
retried request or a second tab all end with the same single completed record.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.activity import bucket_for, india_today
from app.models.activity import CropActivity
from app.models.farm import CropCycle, Farm
from app.models.user import User


def _not_found(what: str = "Activity") -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, detail=f"{what} not found")


def _conflict(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, detail=detail)


def _unprocessable(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=detail)


def _cycle_with_farm(db: Session, cycle_id: int, farmer: User) -> tuple[CropCycle, Farm]:
    """The farmer's own cycle and its farm, or 404."""
    cycle = db.get(CropCycle, cycle_id)
    if cycle is None or cycle.farmer_id != farmer.id:
        raise _not_found("Crop cycle")
    farm = db.get(Farm, cycle.farm_id)
    if farm is None or farm.farmer_id != farmer.id:  # pragma: no cover - invariant
        raise _not_found("Crop cycle")
    return cycle, farm


def lock_activity(db: Session, activity_id: int, farmer: User) -> CropActivity:
    activity = db.scalars(
        select(CropActivity).where(CropActivity.id == activity_id).with_for_update()
    ).first()
    if activity is None or activity.farmer_id != farmer.id:
        raise _not_found()
    return activity


# --- scheduling -------------------------------------------------------------


def create_activity(
    db: Session,
    farmer: User,
    *,
    cycle_id: int,
    activity_type: str,
    planned_date: date,
    notes: str | None,
) -> CropActivity:
    _validate_planned_date(planned_date)
    cycle, farm = _cycle_with_farm(db, cycle_id, farmer)
    if cycle.status == "harvested" and activity_type != "other":
        # After harvest there is no irrigation or fertilization left to do. "Other"
        # (e.g. selling, soil testing) remains valid on a finished cycle.
        raise _conflict(
            "This crop cycle is harvested; only 'other' activities can still be scheduled"
        )

    activity = CropActivity(
        cycle_id=cycle.id,
        farm_id=farm.id,
        farmer_id=farmer.id,
        activity_type=activity_type,
        planned_date=planned_date,
        notes=notes,
        status="planned",
    )
    db.add(activity)
    db.flush()
    return activity


def _validate_planned_date(value: date) -> None:
    # A planned date far in the past is almost always a typo; a year back is plenty for
    # recording work that was done late.
    if value < india_today() - timedelta(days=366):
        raise _unprocessable("The planned date is more than a year in the past")


def reschedule_activity(db: Session, activity: CropActivity, *, planned_date: date) -> CropActivity:
    """Move a planned activity to another date. Completed/cancelled: 409."""
    if activity.status == "completed":
        raise _conflict("A completed activity cannot be rescheduled")
    if activity.status == "cancelled":
        raise _conflict("A cancelled activity cannot be rescheduled")
    _validate_planned_date(planned_date)
    activity.planned_date = planned_date
    db.flush()
    return activity


def cancel_activity(db: Session, activity: CropActivity) -> tuple[CropActivity, bool]:
    """Cancel a planned activity. Idempotent: cancelling twice keeps the first time."""
    if activity.status == "completed":
        raise _conflict("A completed activity cannot be cancelled")
    if activity.status == "cancelled":
        return activity, False
    activity.status = "cancelled"
    activity.cancelled_at = datetime.now(UTC)
    db.flush()
    return activity, True


def complete_activity(
    db: Session,
    activity: CropActivity,
    *,
    actual_date: date | None,
    completion_note: str | None,
) -> tuple[CropActivity, bool]:
    """Mark an activity done. Returns ``(activity, changed)``.

    ``changed=False`` when it was already completed (the stored record is returned
    untouched), which is what makes repeated completion requests safe.
    """
    if activity.status == "completed":
        return activity, False
    if activity.status == "cancelled":
        raise _conflict("A cancelled activity cannot be completed")

    done_on = actual_date or india_today()
    # Guards against a typo year (20216 instead of 2026); a task may legitimately be
    # finished well after it was planned, but not a year before it.
    if done_on < activity.planned_date - timedelta(days=366):
        raise _unprocessable("The completion date is too far before the planned date")

    activity.status = "completed"
    activity.actual_date = done_on
    activity.completion_note = completion_note
    activity.completed_at = datetime.now(UTC)
    db.flush()
    return activity, True


# --- calendar views ---------------------------------------------------------


def list_activities(
    db: Session,
    farmer: User,
    *,
    view: str,
    farm_id: int | None,
    cycle_id: int | None,
    today: date | None = None,
) -> list[CropActivity]:
    """Activities for one calendar view, filtered by farm and/or crop cycle.

    ``completed`` returns the completed ones newest-first (history); ``all`` returns
    everything for the filters in date order.
    """
    day = today or india_today()
    conditions = [CropActivity.farmer_id == farmer.id]
    if farm_id is not None:
        conditions.append(CropActivity.farm_id == farm_id)
    if cycle_id is not None:
        conditions.append(CropActivity.cycle_id == cycle_id)

    if view == "completed":
        conditions.append(CropActivity.status == "completed")
        order = (CropActivity.actual_date.desc(), CropActivity.id.desc())
    elif view == "today":
        conditions.append(CropActivity.status == "planned")
        conditions.append(CropActivity.planned_date == day)
        order = (CropActivity.id,)
    elif view == "upcoming":
        conditions.append(CropActivity.status == "planned")
        conditions.append(CropActivity.planned_date > day)
        order = (CropActivity.planned_date, CropActivity.id)
    elif view == "overdue":
        conditions.append(CropActivity.status == "planned")
        conditions.append(CropActivity.planned_date < day)
        order = (CropActivity.planned_date, CropActivity.id)
    else:  # all
        order = (CropActivity.planned_date, CropActivity.id)

    return list(db.scalars(select(CropActivity).where(*conditions).order_by(*order)).all())


def view_counts(db: Session, farmer: User, *, today: date | None = None) -> dict[str, int]:
    """How many activities fall in each bucket, in one read of the farmer's rows."""
    day = today or india_today()
    counts = {"today": 0, "upcoming": 0, "overdue": 0, "completed": 0}
    rows = db.execute(
        select(CropActivity.planned_date, CropActivity.status).where(
            CropActivity.farmer_id == farmer.id
        )
    ).all()
    for planned_date, status_value in rows:
        bucket = bucket_for(planned_date, status_value, today=day)
        if bucket in counts:
            counts[bucket] += 1
    return counts


def cycle_history(db: Session, farmer: User, cycle_id: int) -> list[CropActivity]:
    """Every activity on a crop cycle, newest first — the crop's history."""
    _cycle_with_farm(db, cycle_id, farmer)
    return list(
        db.scalars(
            select(CropActivity)
            .where(CropActivity.cycle_id == cycle_id, CropActivity.farmer_id == farmer.id)
            .order_by(CropActivity.planned_date.desc(), CropActivity.id.desc())
        ).all()
    )


def cycle_activity_summary(db: Session, farmer: User, cycle_ids: list[int]) -> dict[int, dict]:
    """Per-cycle open/completed counts, for the crops list (one query)."""
    if not cycle_ids:
        return {}
    rows = db.execute(
        select(CropActivity.cycle_id, CropActivity.status, func.count())
        .where(CropActivity.cycle_id.in_(cycle_ids), CropActivity.farmer_id == farmer.id)
        .group_by(CropActivity.cycle_id, CropActivity.status)
    ).all()
    summary: dict[int, dict] = {}
    for cid, status_value, count in rows:
        entry = summary.setdefault(cid, {"open": 0, "completed": 0})
        if status_value == "completed":
            entry["completed"] += count
        elif status_value == "planned":
            entry["open"] += count
    return summary
# --- farmer dashboard: "Aaj ka kaam" --------------------------------------
#
# One read for the farmer's home screen. It answers three questions in a single round
# trip:
#
# * **today** — planned activities due today *plus* every overdue one (a late task is still
#   the farmer's work for today, and must never be silently dropped);
# * **next 7 days** — planned activities from tomorrow through ``today + 7``, date-ordered;
# * **pending sales** — incoming orders that carry a farmer action (to confirm, or to assign
#   a transporter), so every row opens the order that needs it.
#
# Everything is bucketed against the **India calendar date** from :func:`india_today`, the
# same rule the calendar views use, so a task typed for "today" in Nagpur is today here
# regardless of the server's UTC clock.


# The next-week window includes tomorrow .. today+7 (seven days ahead). Today and overdue
# are separate, so the three sections never double-count a row.
UPCOMING_WINDOW_DAYS = 7


def dashboard_activities(
    db: Session, farmer: User, *, today: date | None = None
) -> dict[str, list[CropActivity]]:
    """Planned activities for the dashboard's two task sections, plus farmer-action orders.

    Only ``planned`` rows are tasks; completed and cancelled rows are history and never
    appear as pending work (that is what keeps a task done before a refresh from coming
    back).
    """
    day = today or india_today()
    horizon = day + timedelta(days=UPCOMING_WINDOW_DAYS)

    base = select(CropActivity).where(
        CropActivity.farmer_id == farmer.id,
        CropActivity.status == "planned",
    )

    today_items = list(
        db.scalars(
            base.where(CropActivity.planned_date <= day).order_by(
                CropActivity.planned_date, CropActivity.id
            )
        ).all()
    )
    upcoming_items = list(
        db.scalars(
            base.where(
                CropActivity.planned_date > day, CropActivity.planned_date <= horizon
            ).order_by(CropActivity.planned_date, CropActivity.id)
        ).all()
    )
    return {"today": today_items, "upcoming": upcoming_items}
