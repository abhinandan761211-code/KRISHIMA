"""Pydantic schemas for warehouses and storage bookings (Phase 5A).

Money and quantities use ``Decimal`` and serialise as strings, matching the rest of
the API. Booking dates are half-open: ``start_date`` inclusive, ``end_date`` exclusive.
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, field_validator, model_validator

from app.core.capacity import BookingStatus, StorageType
from app.core.crops import SUPPORTED_DISTRICTS, normalize_district

Qty = Annotated[
    Decimal,
    # Quantities always render with the DB scale so "0" becomes "0.000"; computed
    # values (e.g. free_kg) otherwise lose their trailing zeros.
    PlainSerializer(lambda v: format(v.quantize(Decimal("0.001")), "f"), return_type=str),
]
Money = Annotated[
    Decimal, PlainSerializer(lambda v: format(v.quantize(Decimal("0.01")), "f"), return_type=str)
]

MAX_CAPACITY_KG = Decimal("100000000")
MAX_RATE = Decimal("100000")
MAX_BOOKING_DAYS = 730


class WarehouseCreate(BaseModel):
    name: str = Field(min_length=2, max_length=120, examples=["Nashik Cold Storage"])
    description: str | None = Field(default=None, max_length=2000)
    district: str = Field(min_length=1, max_length=96, examples=["Nashik"])
    storage_type: StorageType = Field(examples=["cold"])
    capacity_kg: Decimal = Field(gt=0, examples=["500"])
    rate_per_kg_per_day: Decimal = Field(gt=0, examples=["0.75"])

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
    def check_ranges(self) -> "WarehouseCreate":
        if self.capacity_kg > MAX_CAPACITY_KG:
            raise ValueError(f"capacity_kg exceeds maximum of {MAX_CAPACITY_KG} kg")
        if self.rate_per_kg_per_day > MAX_RATE:
            raise ValueError(f"rate_per_kg_per_day exceeds maximum of {MAX_RATE}")
        if self.rate_per_kg_per_day.as_tuple().exponent < -2:
            raise ValueError("rate_per_kg_per_day supports at most 2 decimal places")
        return self


class WarehouseUpdate(BaseModel):
    """Partial update; omitted fields are unchanged."""

    name: str | None = Field(default=None, min_length=2, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    district: str | None = Field(default=None, min_length=1, max_length=96)
    storage_type: StorageType | None = None
    capacity_kg: Decimal | None = Field(default=None, gt=0)
    rate_per_kg_per_day: Decimal | None = Field(default=None, gt=0)
    is_active: bool | None = None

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
    def require_a_field(self) -> "WarehouseUpdate":
        if not self.model_fields_set:
            raise ValueError("provide at least one field to update")
        return self


class WarehouseRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    operator_id: int
    name: str
    description: str | None
    district: str
    storage_type: StorageType
    capacity_kg: Qty
    rate_per_kg_per_day: Money
    is_active: bool
    created_at: datetime
    updated_at: datetime


class OccupancyDay(BaseModel):
    day: date
    occupied_kg: Qty
    free_kg: Qty


class WarehouseAvailability(BaseModel):
    """Concurrent-occupancy summary for a warehouse over a window."""

    warehouse_id: int
    capacity_kg: Qty
    peak_occupied_kg: Qty
    peak_free_kg: Qty
    window_start: date
    window_end: date
    days: list[OccupancyDay]


class WarehouseDetail(WarehouseRead):
    availability: WarehouseAvailability | None = None


class WarehousePage(BaseModel):
    items: list[WarehouseRead]
    total: int
    limit: int
    offset: int


class BookingCreate(BaseModel):
    warehouse_id: int = Field(gt=0)
    quantity_kg: Decimal = Field(gt=0, examples=["300"])
    # Inclusive start, exclusive end.
    start_date: date = Field(examples=["2026-12-01"])
    end_date: date = Field(examples=["2026-12-08"])

    @model_validator(mode="after")
    def check_dates(self) -> "BookingCreate":
        if self.end_date <= self.start_date:
            raise ValueError("end_date must be after start_date (start inclusive, end exclusive)")
        days = (self.end_date - self.start_date).days
        if days > MAX_BOOKING_DAYS:
            raise ValueError(f"a booking may span at most {MAX_BOOKING_DAYS} days")
        return self

    @property
    def days(self) -> int:
        return (self.end_date - self.start_date).days


class BookingRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    warehouse_id: int
    requester_id: int
    warehouse_name: str
    quantity_kg: Qty
    rate_per_kg_per_day: Money
    total_amount: Money
    start_date: date
    end_date: date
    days: int = 0
    status: BookingStatus
    confirmed_at: datetime | None
    cancelled_at: datetime | None
    cancelled_by: str | None
    created_at: datetime
    updated_at: datetime

    @model_validator(mode="after")
    def derive_days(self) -> "BookingRead":
        # Derived from the half-open range so clients never recompute it.
        self.days = (self.end_date - self.start_date).days
        return self


class BookingPage(BaseModel):
    items: list[BookingRead]
    total: int
    limit: int
    offset: int


# --- physical stock (Phase 28) -------------------------------------------------


class StockLotCreate(BaseModel):
    """Receive a crop lot against a confirmed booking."""

    crop: str = Field(min_length=1, max_length=64)
    grade: str = Field(pattern="^[ABC]$")
    quantity_kg: Decimal = Field(gt=0)
    # Optional: a retried submission with the same key returns the first receipt.
    idempotency_key: str | None = Field(default=None, min_length=8, max_length=64)

    @field_validator("crop")
    @classmethod
    def strip_crop(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("crop must not be blank")
        return value


class StockDispatchCreate(BaseModel):
    """Dispatch part or all of a received lot."""

    quantity_kg: Decimal = Field(gt=0)
    idempotency_key: str | None = Field(default=None, min_length=8, max_length=64)


class StockMovementRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    lot_id: int
    warehouse_id: int
    booking_id: int
    direction: str
    quantity_kg: Qty
    actor_id: int
    created_at: datetime


class StockLotRead(BaseModel):
    """A lot with its remaining stock, which is derived from its movements."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    booking_id: int
    warehouse_id: int
    requester_id: int
    crop: str
    grade: str
    received_kg: Qty
    # received_kg minus everything dispatched; never negative.
    remaining_kg: Qty
    received_by: int
    created_at: datetime


class StockLotPage(BaseModel):
    items: list[StockLotRead]
    total: int
    limit: int
    offset: int


class StockMovementPage(BaseModel):
    items: list[StockMovementRead]
    total: int
    limit: int
    offset: int


class WarehouseStockSummary(BaseModel):
    """What one warehouse is physically holding right now."""

    warehouse_id: int
    capacity_kg: Qty
    stored_kg: Qty
    free_kg: Qty
    lot_count: int


class RequesterBalanceRow(BaseModel):
    booking_id: int
    warehouse_id: int
    warehouse_name: str
    start_date: date
    end_date: date
    reserved_kg: Qty
    received_kg: Qty
    dispatched_kg: Qty
    stored_kg: Qty


class RequesterStorageSummary(BaseModel):
    """A farmer's own storage position across their confirmed bookings, with totals."""

    bookings: list[RequesterBalanceRow]
    reserved_kg: Qty
    received_kg: Qty
    dispatched_kg: Qty
    stored_kg: Qty
