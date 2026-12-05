"""Pydantic schemas for worker profiles and job hiring (Phase 5B).

Money is INR per day, quantities are plain ints (positions), and dates are half-open
``[start_date, end_date)``. Decimals serialise as strings like the rest of the API.
"""

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PlainSerializer,
    field_serializer,
    field_validator,
    model_validator,
)

from app.core.crops import SUPPORTED_DISTRICTS, normalize_district
from app.core.hiring import ApplicationStatus, JobStatus

Money = Annotated[
    Decimal, PlainSerializer(lambda v: format(v.quantize(Decimal("0.01")), "f"), return_type=str)
]

MAX_DAILY_RATE = Decimal("100000")
MAX_JOB_DAYS = 365


def _clean_skill(value: str) -> str:
    """Skills are lowercase slugs: "Tractor Driving" -> "tractor_driving"."""
    slug = "_".join(value.strip().lower().replace("-", "_").split())
    if not slug:
        raise ValueError("skill must not be blank")
    if len(slug) > 48:
        raise ValueError("skill must be at most 48 characters")
    return slug


def _clean_skills(values: list[str]) -> list[str]:
    seen: dict[str, None] = {}
    for v in values:
        seen.setdefault(_clean_skill(v), None)
    return list(seen)


class WorkerProfileUpsert(BaseModel):
    display_name: str = Field(min_length=2, max_length=120)
    district: str = Field(min_length=1, max_length=96, examples=["Nashik"])
    skills: list[str] = Field(min_length=1, max_length=20, examples=[["harvesting", "tractor_driving"]])
    expected_daily_rate: Decimal = Field(gt=0, examples=["450.00"])
    bio: str | None = Field(default=None, max_length=2000)
    experience_years: int | None = Field(default=None, ge=0, le=70)
    is_available: bool = True

    @field_validator("display_name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            raise ValueError("display_name must not be blank")
        return value

    @field_validator("district")
    @classmethod
    def valid_district(cls, value: str) -> str:
        district = normalize_district(value)
        if district not in SUPPORTED_DISTRICTS:
            raise ValueError(f"unsupported district {value!r}; see GET /api/v1/listings/districts")
        return district

    @field_validator("skills")
    @classmethod
    def clean_skills_field(cls, value: list[str]) -> list[str]:
        return _clean_skills(value)

    @model_validator(mode="after")
    def check_rate(self) -> "WorkerProfileUpsert":
        if self.expected_daily_rate > MAX_DAILY_RATE:
            raise ValueError(f"expected_daily_rate exceeds {MAX_DAILY_RATE}")
        if self.expected_daily_rate.as_tuple().exponent < -2:
            raise ValueError("expected_daily_rate supports at most 2 decimal places")
        return self


class WorkerProfileUpdate(BaseModel):
    display_name: str | None = Field(default=None, min_length=2, max_length=120)
    district: str | None = Field(default=None, min_length=1, max_length=96)
    skills: list[str] | None = Field(default=None, min_length=1, max_length=20)
    expected_daily_rate: Decimal | None = Field(default=None, gt=0)
    bio: str | None = Field(default=None, max_length=2000)
    experience_years: int | None = Field(default=None, ge=0, le=70)
    is_available: bool | None = None

    @field_validator("district")
    @classmethod
    def valid_district(cls, value: str | None) -> str | None:
        if value is None:
            return None
        district = normalize_district(value)
        if district not in SUPPORTED_DISTRICTS:
            raise ValueError(f"unsupported district {value!r}")
        return district

    @field_validator("skills")
    @classmethod
    def clean_skills_field(cls, value: list[str] | None) -> list[str] | None:
        return None if value is None else _clean_skills(value)

    @model_validator(mode="after")
    def require_a_field(self) -> "WorkerProfileUpdate":
        if not self.model_fields_set:
            raise ValueError("provide at least one field to update")
        return self


class WorkerProfileRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    display_name: str
    district: str
    skills: list[str]
    expected_daily_rate: Money
    bio: str | None
    experience_years: int | None = None
    is_available: bool
    created_at: datetime
    updated_at: datetime


class JobCreate(BaseModel):
    title: str = Field(min_length=3, max_length=140)
    description: str = Field(min_length=10, max_length=4000)
    district: str = Field(min_length=1, max_length=96, examples=["Nashik"])
    required_skill: str = Field(min_length=1, max_length=48, examples=["harvesting"])
    start_date: date = Field(examples=["2026-12-05"])
    end_date: date = Field(examples=["2026-12-12"])
    workers_needed: int = Field(gt=0, le=500, examples=[3])
    offered_daily_rate: Decimal = Field(gt=0, examples=["450.00"])

    @field_validator("title", "description")
    @classmethod
    def clean_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("must not be blank")
        return value

    @field_validator("district")
    @classmethod
    def valid_district(cls, value: str) -> str:
        district = normalize_district(value)
        if district not in SUPPORTED_DISTRICTS:
            raise ValueError(f"unsupported district {value!r}")
        return district

    @field_validator("required_skill")
    @classmethod
    def clean_skill(cls, value: str) -> str:
        return _clean_skill(value)

    @model_validator(mode="after")
    def check_ranges(self) -> "JobCreate":
        # Half-open range must be non-empty; the DB has the same CHECK as a backstop.
        if self.end_date <= self.start_date:
            raise ValueError("end_date must be after start_date (start inclusive, end exclusive)")
        if self.days > MAX_JOB_DAYS:
            raise ValueError(f"a job may span at most {MAX_JOB_DAYS} days")
        if self.offered_daily_rate > MAX_DAILY_RATE:
            raise ValueError(f"offered_daily_rate exceeds {MAX_DAILY_RATE}")
        if self.offered_daily_rate.as_tuple().exponent < -2:
            raise ValueError("offered_daily_rate supports at most 2 decimal places")
        return self

    @property
    def days(self) -> int:
        return (self.end_date - self.start_date).days


class JobRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    employer_id: int
    title: str
    description: str
    district: str
    required_skill: str
    start_date: date
    end_date: date
    days: int = 0
    workers_needed: int
    offered_daily_rate: Money
    status: JobStatus
    closed_at: datetime | None
    hired_count: int = 0
    remaining_positions: int = 0
    created_at: datetime
    updated_at: datetime

    @model_validator(mode="after")
    def derive_days(self) -> "JobRead":
        self.days = (self.end_date - self.start_date).days
        return self


class JobPage(BaseModel):
    items: list[JobRead]
    total: int
    limit: int
    offset: int


class ApplicationCreate(BaseModel):
    message: str | None = Field(default=None, max_length=1000)


class ApplicationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    job_id: int
    worker_id: int
    job_title: str
    district: str
    required_skill: str
    offered_daily_rate: Money
    agreed_rate: Money | None = None
    rate_unit: str = "daily"
    source: str = "application"
    invited_by: int | None = None
    start_date: date
    end_date: date
    days: int = 0
    status: ApplicationStatus
    message: str | None
    decided_at: datetime | None
    cancelled_at: datetime | None
    cancelled_by: str | None
    created_at: datetime
    updated_at: datetime

    @field_serializer("decided_at", "cancelled_at", "created_at", "updated_at")
    def _serialise_utc(self, value: datetime | None) -> str | None:
        # Hiring's *business dates* are India dates, but its event instants are UTC.
        # Without this the connection's timezone (Asia/Kolkata here) leaked into the
        # payload, so a cancellation came back as +05:30 while attendance came back as Z.
        if value is None:
            return None
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.astimezone(UTC).isoformat().replace("+00:00", "Z")

    @model_validator(mode="after")
    def derive_days(self) -> "ApplicationRead":
        self.days = (self.end_date - self.start_date).days
        return self


class ApplicationPage(BaseModel):
    items: list[ApplicationRead]
    total: int
    limit: int
    offset: int


class WorkerPage(BaseModel):
    items: list[WorkerProfileRead]
    total: int
    limit: int
    offset: int


# --- Worker Account: invitations, availability, My Work, dashboard, cases ------


class InvitationCreate(BaseModel):
    worker_id: int = Field(gt=0)
    message: str | None = Field(default=None, max_length=1000)


class AvailabilityUpsert(BaseModel):
    """A window ``[start_date, end_date)`` the worker is **not** available for work."""

    start_date: date
    end_date: date
    reason: str | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def _range(self) -> "AvailabilityUpsert":
        if self.end_date <= self.start_date:
            raise ValueError("end_date must be after start_date (start inclusive, end exclusive)")
        return self


class AvailabilityRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    worker_id: int
    start_date: date
    end_date: date
    reason: str | None
    created_at: datetime


class AvailabilityPage(BaseModel):
    items: list[AvailabilityRead]
    total: int


class MyWorkItem(BaseModel):
    """One assignment grouped by where it sits in time relative to today (IST)."""

    application_id: int
    job_id: int
    job_title: str
    district: str
    required_skill: str
    source: str
    rate: Money
    rate_unit: str
    start_date: date
    end_date: date
    status: ApplicationStatus


class MyWorkGroups(BaseModel):
    current: list[MyWorkItem]
    upcoming: list[MyWorkItem]
    completed: list[MyWorkItem]


class WorkerEarnings(BaseModel):
    """Pending vs received wages, and daily/monthly earnings buckets.

    ``pending`` counts **approved but unpaid** days (the money still owed). ``received`` counts
    recorded payments dated by ``paid_at``. Daily/monthly buckets use the **workday** (IST) of
    the approved attendance day for earnings and the payment date for receipts.
    """

    worker_id: int
    pending_total: Money
    received_total: Money
    earned_total: Money
    approved_days: int
    paid_days: int
    daily: list["EarningsBucket"]
    monthly: list["EarningsBucket"]


class EarningsBucket(BaseModel):
    period: str  # "2026-12-05" for daily, "2026-12" for monthly
    earned: Money
    received: Money
    days: int


class WorkerDashboard(BaseModel):
    worker_id: int
    has_profile: bool
    available_jobs: int
    pending_invitations: int
    pending_applications: int
    current_assignments: int
    upcoming_assignments: int
    completed_assignments: int
    pending_wages: Money
    received_wages: Money
    unread_notifications: int


WorkerEarnings.model_rebuild()


# --- Worker support cases ------------------------------------------------------


class WorkerCaseCreate(BaseModel):
    application_id: int = Field(gt=0)
    category: Literal["wage", "attendance", "workplace", "other"]
    subject: str = Field(min_length=3, max_length=140)
    body: str = Field(min_length=10, max_length=4000)

    @field_validator("subject", "body")
    @classmethod
    def _clean(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("must not be blank")
        return value


class WorkerCaseReply(BaseModel):
    body: str = Field(min_length=1, max_length=4000)


class WorkerCaseMessageRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    case_id: int
    author_id: int
    author_role: str
    body: str
    created_at: datetime


class WorkerCaseRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    worker_id: int
    application_id: int
    job_id: int
    category: str
    subject: str
    status: str
    created_at: datetime
    updated_at: datetime
    messages: list[WorkerCaseMessageRead] = []


class WorkerCasePage(BaseModel):
    items: list[WorkerCaseRead]
    total: int
    limit: int
    offset: int
