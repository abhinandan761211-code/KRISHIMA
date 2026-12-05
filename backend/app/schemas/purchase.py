"""Schemas for buyer purchase requests (Phase 19).

Quantities are entered in kg or quintals and returned in kg (strings, like every quantity
in the project); the entered value/unit is kept for display. Prices are INR per kg.
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, field_validator, model_validator

from app.core.crops import SUPPORTED_CROPS, SUPPORTED_DISTRICTS, normalize_crop, normalize_district
from app.core.purchase import MAX_QUANTITY_KG, MAX_PRICE_PER_KG, RequestStatus
from app.core.units import QuantityUnit, parse_unit, to_kg

Qty = Annotated[Decimal, PlainSerializer(lambda v: format(v, "f"), return_type=str)]
Money = Annotated[
    Decimal, PlainSerializer(lambda v: format(v.quantize(Decimal("0.01")), "f"), return_type=str)
]


class _RequestFields(BaseModel):
    crop: str = Field(min_length=1, max_length=64, examples=["onion"])
    quantity: Decimal = Field(gt=0, examples=[20])
    unit: QuantityUnit = Field(
        default=QuantityUnit.QUINTAL,
        description="Entered unit; quintal = 100 kg. Stored and returned in kg.",
        examples=["quintal"],
    )
    district: str = Field(min_length=1, max_length=96, examples=["Nashik"])
    max_price_per_kg: Decimal = Field(
        gt=0, examples=["18.50"], description="INR per kg — the most the requester will pay"
    )
    required_by: date = Field(examples=["2026-12-20"])
    notes: str | None = Field(default=None, max_length=500)

    @field_validator("unit", mode="before")
    @classmethod
    def normalise_unit(cls, value: object) -> object:
        if isinstance(value, str):
            return parse_unit(value)
        return value

    @field_validator("crop")
    @classmethod
    def valid_crop(cls, value: str) -> str:
        crop = normalize_crop(value)
        if crop not in SUPPORTED_CROPS:
            raise ValueError(f"unsupported crop {value!r}; see GET /api/v1/listings/crops")
        return crop

    @field_validator("district")
    @classmethod
    def valid_district(cls, value: str) -> str:
        district = normalize_district(value)
        if district not in SUPPORTED_DISTRICTS:
            raise ValueError(f"unsupported district {value!r}; see GET /api/v1/listings/districts")
        return district

    @field_validator("notes")
    @classmethod
    def strip_notes(cls, value: str | None) -> str | None:
        return " ".join((value or "").split()) or None

    @model_validator(mode="after")
    def check_ranges(self) -> "_RequestFields":
        quantity_kg = to_kg(self.quantity, QuantityUnit(self.unit))
        if quantity_kg > MAX_QUANTITY_KG:
            raise ValueError(f"quantity exceeds maximum of {MAX_QUANTITY_KG} kg")
        if (quantity_kg * 1000) % 1 != 0:
            raise ValueError("quantity supports at most 3 decimal places (grams)")
        if self.max_price_per_kg > MAX_PRICE_PER_KG:
            raise ValueError(f"max_price_per_kg exceeds maximum of {MAX_PRICE_PER_KG}")
        if self.max_price_per_kg.as_tuple().exponent < -2:  # type: ignore[operator]
            raise ValueError("max_price_per_kg supports at most 2 decimal places")
        return self

    @property
    def quantity_kg(self) -> Decimal:
        return to_kg(self.quantity, QuantityUnit(self.unit))


class RequestCreate(_RequestFields):
    """Post a purchase request. The requester is the authenticated account."""


class RequestUpdate(BaseModel):
    """Partial edit. Omitted fields are unchanged."""

    crop: str | None = Field(default=None, min_length=1, max_length=64)
    quantity: Decimal | None = Field(default=None, gt=0)
    unit: QuantityUnit | None = None
    district: str | None = Field(default=None, min_length=1, max_length=96)
    max_price_per_kg: Decimal | None = Field(default=None, gt=0)
    required_by: date | None = None
    notes: str | None = Field(default=None, max_length=500)

    @field_validator("unit", mode="before")
    @classmethod
    def normalise_unit(cls, value: object) -> object:
        if isinstance(value, str):
            return parse_unit(value)
        return value

    @field_validator("crop")
    @classmethod
    def valid_crop(cls, value: str | None) -> str | None:
        if value is None:
            return None
        crop = normalize_crop(value)
        if crop not in SUPPORTED_CROPS:
            raise ValueError(f"unsupported crop {value!r}")
        return crop

    @field_validator("district")
    @classmethod
    def valid_district(cls, value: str | None) -> str | None:
        if value is None:
            return None
        district = normalize_district(value)
        if district not in SUPPORTED_DISTRICTS:
            raise ValueError(f"unsupported district {value!r}")
        return district

    @field_validator("notes")
    @classmethod
    def strip_notes(cls, value: str | None) -> str | None:
        return " ".join((value or "").split()) or None

    @model_validator(mode="after")
    def require_at_least_one_field(self) -> "RequestUpdate":
        if not self.model_fields_set:
            raise ValueError("provide at least one field to update")
        if self.quantity is not None and self.unit is None:
            raise ValueError("quantity requires the unit it is expressed in (kg or quintal)")
        if self.max_price_per_kg is not None and self.max_price_per_kg.as_tuple().exponent < -2:  # type: ignore[operator]
            raise ValueError("max_price_per_kg supports at most 2 decimal places")
        return self


class RequestRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    requester_id: int
    crop: str
    district: str
    quantity_kg: Qty
    input_quantity: Qty
    input_unit: QuantityUnit
    max_price_per_kg: Money
    required_by: date
    notes: str | None
    status: RequestStatus
    closed_at: datetime | None
    created_at: datetime
    updated_at: datetime
    # Derived for display, so the UI does not have to recompute "is this still live".
    expired: bool = False
    # Kg still needed after confirmed/completed fulfilment (Phase 21).
    remaining_kg: Qty | None = None
    # The requester's display name; shown to farmers so a request has a face.
    requester_name: str | None = None


class RequestPage(BaseModel):
    items: list[RequestRead]
    total: int
    limit: int
    offset: int


class RequestClosed(BaseModel):
    id: int
    status: RequestStatus
    closed_at: datetime | None


__all__ = [
    "RequestClosed",
    "RequestCreate",
    "RequestPage",
    "RequestRead",
    "RequestUpdate",
]
