"""Pydantic schemas for equipment listings and rentals (Phase 5C).

Dates are half-open ``[start_date, end_date)`` and ``days`` is derived server-side.
Money is INR per day and serialises as a string.
"""

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated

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
from app.core.equipment import (
    EquipmentStatus,
    EquipmentType,
    PricingUnit,
    RentalStatus,
)

Money = Annotated[
    Decimal, PlainSerializer(lambda v: format(v.quantize(Decimal("0.01")), "f"), return_type=str)
]

MAX_DAILY_RATE = Decimal("100000")
MAX_HOURLY_RATE = Decimal("50000")
MAX_RENTAL_DAYS = 365
MAX_RENTAL_HOURS = 24 * 30
MAX_MINIMUM_HOURS = 24


class EquipmentCreate(BaseModel):
    name: str = Field(min_length=2, max_length=120, examples=["Mahindra 575 DI"])
    equipment_type: EquipmentType = Field(examples=["tractor"])
    district: str = Field(min_length=1, max_length=96, examples=["Nashik"])
    description: str | None = Field(default=None, max_length=2000)
    daily_rate: Decimal = Field(gt=0, examples=["1200.00"])
    hourly_rate: Decimal | None = Field(
        default=None, gt=0, examples=["250.00"], description="Optional INR per hour"
    )
    minimum_hours: int | None = Field(
        default=None, ge=1, le=MAX_MINIMUM_HOURS, description="Smallest billable hourly block"
    )

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            raise ValueError("name must not be blank")
        return value

    @field_validator("description")
    @classmethod
    def clean_description(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return value or None

    @field_validator("district")
    @classmethod
    def valid_district(cls, value: str) -> str:
        district = normalize_district(value)
        if district not in SUPPORTED_DISTRICTS:
            raise ValueError(f"unsupported district {value!r}; see GET /api/v1/listings/districts")
        return district

    @model_validator(mode="after")
    def check_rate(self) -> "EquipmentCreate":
        if self.daily_rate > MAX_DAILY_RATE:
            raise ValueError(f"daily_rate exceeds {MAX_DAILY_RATE}")
        if self.daily_rate.as_tuple().exponent < -2:
            raise ValueError("daily_rate supports at most 2 decimal places")
        if self.hourly_rate is not None:
            if self.hourly_rate > MAX_HOURLY_RATE:
                raise ValueError(f"hourly_rate exceeds {MAX_HOURLY_RATE}")
            if self.hourly_rate.as_tuple().exponent < -2:
                raise ValueError("hourly_rate supports at most 2 decimal places")
        if self.minimum_hours is not None and self.hourly_rate is None:
            raise ValueError("minimum_hours needs an hourly_rate")
        return self


class EquipmentUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    equipment_type: EquipmentType | None = None
    district: str | None = Field(default=None, min_length=1, max_length=96)
    description: str | None = Field(default=None, max_length=2000)
    daily_rate: Decimal | None = Field(default=None, gt=0)
    hourly_rate: Decimal | None = Field(default=None, gt=0)
    minimum_hours: int | None = Field(default=None, ge=1, le=MAX_MINIMUM_HOURS)
    status: EquipmentStatus | None = None

    @field_validator("district")
    @classmethod
    def valid_district(cls, value: str | None) -> str | None:
        if value is None:
            return None
        district = normalize_district(value)
        if district not in SUPPORTED_DISTRICTS:
            raise ValueError(f"unsupported district {value!r}")
        return district

    @model_validator(mode="after")
    def require_a_field(self) -> "EquipmentUpdate":
        if not self.model_fields_set:
            raise ValueError("provide at least one field to update")
        return self


class EquipmentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    owner_id: int
    name: str
    equipment_type: EquipmentType
    district: str
    description: str | None
    daily_rate: Money
    hourly_rate: Money | None = None
    minimum_hours: int | None = None
    status: EquipmentStatus
    created_at: datetime
    updated_at: datetime
    # Operator-led services (e.g. drone spraying) must be quoted before booking.
    requires_service_quote: bool = False


class BookedRange(BaseModel):
    """A confirmed date range. Deliberately carries **no renter details**."""

    start_date: date
    end_date: date


class EquipmentAvailability(BaseModel):
    equipment_id: int
    window_start: date
    window_end: date
    available: bool
    booked: list[BookedRange]
    # Scheduled maintenance windows. Dates only — the reason is owner-only.
    maintenance: list[BookedRange] = []


class EquipmentDetail(EquipmentRead):
    availability: EquipmentAvailability | None = None


class EquipmentPage(BaseModel):
    items: list[EquipmentRead]
    total: int
    limit: int
    offset: int


class RentalCreate(BaseModel):
    equipment_id: int = Field(gt=0)
    start_date: date = Field(examples=["2026-12-05"])
    end_date: date = Field(examples=["2026-12-09"])
    pricing_unit: PricingUnit | None = Field(
        default=None,
        description="Price by the day (end date exclusive) or by the hour (hours required)",
    )
    hours: int | None = Field(
        default=None, ge=1, le=MAX_RENTAL_HOURS, description="Required when pricing by the hour"
    )

    @model_validator(mode="after")
    def check_dates(self) -> "RentalCreate":
        if self.end_date <= self.start_date:
            raise ValueError("end_date must be after start_date (start inclusive, end exclusive)")
        if (self.end_date - self.start_date).days > MAX_RENTAL_DAYS:
            raise ValueError(f"a rental may span at most {MAX_RENTAL_DAYS} days")
        if self.pricing_unit == PricingUnit.HOUR:
            if self.hours is None:
                raise ValueError("hours is required when pricing_unit is 'hour'")
        elif self.hours is not None:
            raise ValueError("hours only applies when pricing_unit is 'hour'")
        return self

    @property
    def days(self) -> int:
        return (self.end_date - self.start_date).days


class RentalRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    equipment_id: int
    renter_id: int
    owner_id: int
    equipment_name: str
    equipment_type: EquipmentType
    district: str
    daily_rate: Money
    total_amount: Money
    start_date: date
    end_date: date
    days: int = 0
    pricing_unit: PricingUnit = PricingUnit.DAY
    hourly_rate: Money | None = None
    rented_hours: int | None = None
    status: RentalStatus
    confirmed_at: datetime | None
    completed_at: datetime | None = None
    cancelled_at: datetime | None
    cancelled_by: str | None
    created_at: datetime
    updated_at: datetime

    @model_validator(mode="after")
    def derive_days(self) -> "RentalRead":
        self.days = (self.end_date - self.start_date).days
        return self


class RentalPage(BaseModel):
    items: list[RentalRead]
    total: int
    limit: int
    offset: int


class EquipmentTypesResponse(BaseModel):
    types: list[str]


# --- maintenance blocks (Phase 31) --------------------------------------------


class MaintenanceCreate(BaseModel):
    """Schedule maintenance on the owner's own machine.

    Dates are half-open ``[start_date, end_date)``: the start day is inclusive, the end
    day exclusive, matching rentals.
    """

    reason: str = Field(min_length=3, max_length=1000)
    start_date: date = Field(examples=["2026-12-10"])
    end_date: date = Field(examples=["2026-12-12"])

    @field_validator("reason")
    @classmethod
    def clean_reason(cls, value: str) -> str:
        value = " ".join(value.split())
        if len(value) < 3:
            raise ValueError("reason must be at least 3 characters")
        return value

    @model_validator(mode="after")
    def check_range(self) -> "MaintenanceCreate":
        if self.end_date <= self.start_date:
            raise ValueError("end_date must be after start_date (start inclusive, end exclusive)")
        return self


class MaintenanceRead(BaseModel):
    """A maintenance block, including the internal reason — owner-facing only."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    equipment_id: int
    reason: str
    start_date: date
    end_date: date
    status: str
    cancelled_at: datetime | None
    created_at: datetime

    @field_serializer("cancelled_at", "created_at")
    def _serialise_utc(self, value: datetime | None) -> str | None:
        if value is None:
            return None
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


# --- operator-led service quotes (drone spraying) -----------------------------


class ServiceRequestCreate(BaseModel):
    equipment_id: int = Field(gt=0)
    acres: Decimal = Field(gt=0, examples=["2.5"])
    requested_date: date = Field(examples=["2026-12-10"])
    notes: str | None = Field(default=None, max_length=1000)


class ServiceQuoteSubmit(BaseModel):
    amount: Decimal = Field(gt=0, examples=["3500.00"], description="Fixed price for the job")
    note: str | None = Field(default=None, max_length=1000)


class ServiceQuoteRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    equipment_id: int
    requester_id: int
    owner_id: int
    equipment_name: str
    district: str
    acres: Decimal
    requested_date: date
    notes: str | None
    status: str
    quoted_amount: Money | None = None
    quote_note: str | None = None
    quoted_at: datetime | None
    decided_at: datetime | None
    rental_id: int | None = None
    created_at: datetime
    updated_at: datetime


class ServiceQuotePage(BaseModel):
    items: list[ServiceQuoteRead]
    total: int
