"""Crop calendar rules (Phase 14).

The calendar's "today" is the **India calendar date**, not the server's local date and
not UTC: at 03:00 UTC it is already 08:30 IST, and a farmer planning irrigation for
"today" must see it under *Today*. :func:`india_today` is the single source of that date;
every view and every validation uses it.

Views, for a *planned* activity::

    planned_date <  india_today  -> overdue
    planned_date == india_today  -> today
    planned_date >  india_today  -> upcoming

Completed and cancelled activities never appear in those three views; completed ones
stay in the crop history.
"""

from datetime import UTC, date, datetime, timedelta, timezone

# India has no daylight saving, so a fixed +05:30 offset is exact.
IST = timezone(timedelta(hours=5, minutes=30))

ACTIVITY_TYPES: tuple[str, ...] = ("sowing", "irrigation", "fertilization", "harvesting", "other")
ACTIVITY_LABELS: dict[str, str] = {
    "sowing": "Sowing",
    "irrigation": "Irrigation",
    "fertilization": "Fertilization",
    "harvesting": "Harvesting",
    "other": "Other",
}

ACTIVITY_STATUSES: tuple[str, ...] = ("planned", "completed", "cancelled")

# Calendar buckets a caller may ask for.
VIEWS: tuple[str, ...] = ("today", "upcoming", "overdue", "completed", "all")

NOTES_MAX_LENGTH = 1000


def india_today(now: datetime | None = None) -> date:
    """The calendar date in India right now (or at ``now``)."""
    moment = now or datetime.now(UTC)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(IST).date()


def bucket_for(planned_date: date, status_value: str, *, today: date) -> str:
    """Which calendar bucket an activity belongs to (``completed`` for history)."""
    if status_value == "completed":
        return "completed"
    if status_value == "cancelled":
        return "cancelled"
    if planned_date < today:
        return "overdue"
    if planned_date == today:
        return "today"
    return "upcoming"
