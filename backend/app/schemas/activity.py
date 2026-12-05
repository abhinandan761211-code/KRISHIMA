"""Schemas for crop calendar activities (Phase 14). All labels are English."""

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.activity import NOTES_MAX_LENGTH

ActivityType = Literal["sowing", "irrigation", "fertilization", "harvesting", "other"]
ActivityStatus = Literal["planned", "completed", "cancelled"]
CalendarView = Literal["today", "upcoming", "overdue", "completed", "all"]


class ActivityCreate(BaseModel):
    """Schedule one activity on one of the farmer's crop cycles."""

    cycle_id: int = Field(gt=0)
    activity_type: ActivityType
    planned_date: date = Field(examples=["2026-12-05"])
    notes: str | None = Field(default=None, max_length=NOTES_MAX_LENGTH)

    @field_validator("notes")
    @classmethod
    def strip_notes(cls, value: str | None) -> str | None:
        return (value or "").strip() or None


class ActivityReschedule(BaseModel):
    planned_date: date = Field(examples=["2026-12-08"])


class ActivityComplete(BaseModel):
    """Mark done. ``actual_date`` defaults to the India calendar date."""

    actual_date: date | None = None
    completion_note: str | None = Field(default=None, max_length=NOTES_MAX_LENGTH)

    @field_validator("completion_note")
    @classmethod
    def strip_note(cls, value: str | None) -> str | None:
        return (value or "").strip() or None


class ActivityRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    cycle_id: int
    farm_id: int
    activity_type: ActivityType
    planned_date: date
    notes: str | None
    status: ActivityStatus
    actual_date: date | None
    completion_note: str | None
    completed_at: datetime | None
    cancelled_at: datetime | None
    created_at: datetime
    updated_at: datetime
    # --- resolved for display, so an activity card needs no extra lookups ---
    farm_name: str | None = None
    crop: str | None = None
    variety: str | None = None
    # Which calendar bucket it is in **today in India** (``today``/``upcoming``/
    # ``overdue``/``completed``/``cancelled``).
    bucket: str | None = None


class ActivityPage(BaseModel):
    items: list[ActivityRead]
    total: int
    view: CalendarView
    # Calendar date in India that the buckets were computed against.
    today: date
    counts: dict[str, int] = Field(default_factory=dict)


class PendingSale(BaseModel):
    """One incoming order that needs the farmer to act, for the dashboard.

    ``next_action`` is the stable code from the order service (``confirm`` /
    ``assign_transporter`` / …); the UI maps it to a label and opens that order screen.
    """

    order_id: int
    crop: str
    quantity_kg: str
    total_amount: str
    buyer_id: int
    status: str
    next_action: str


class TodayDashboard(BaseModel):
    """The farmer's home screen: today's work, the next week, and sales awaiting a reply."""

    # India calendar date the sections were computed against (shown so the farmer can see
    # which day "today" means).
    today: date
    # Planned activities due today, plus **any overdue** ones (``bucket='overdue'`` marks them).
    today_items: list[ActivityRead]
    # Planned activities tomorrow .. today + 7, date-ordered.
    upcoming_items: list[ActivityRead]
    # Incoming orders where the farmer is the one to act (confirm / assign transporter).
    pending_sales: list[PendingSale]
    counts: dict[str, int] = Field(default_factory=dict)


__all__ = [
    "ActivityComplete",
    "ActivityCreate",
    "ActivityPage",
    "ActivityRead",
    "ActivityReschedule",
    "PendingSale",
    "TodayDashboard",
]
