"""Pydantic schemas for crop listings (Phase 2).

Farmers enter a quantity with a unit (``kg`` or ``quintal``); the API stores and
returns kilograms. Money is ``Decimal`` in INR per kg and serialises as a string
(``"18.50"``) so no float rounding can creep into prices or quantities.
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, field_validator, model_validator

from app.core.crops import (
    SUPPORTED_CROPS,
    SUPPORTED_DISTRICTS,
    CropGrade,
    ListingStatus,
    normalize_crop,
    normalize_district,
)
from app.core.units import QuantityUnit, parse_unit, to_kg

Qty = Annotated[Decimal, PlainSerializer(lambda v: format(v, "f"), return_type=str)]
Money = Annotated[Decimal, PlainSerializer(lambda v: format(v.quantize(Decimal("0.01")), "f"), return_type=str)]

MAX_QUANTITY_KG = Decimal("100000000")
MAX_PRICE_PER_KG = Decimal("1000000")


class ListingCreate(BaseModel):
    crop: str = Field(min_length=1, max_length=64, examples=["onion"])
    grade: CropGrade
    quantity: Decimal = Field(gt=0, examples=[20])
    unit: QuantityUnit = Field(
        default=QuantityUnit.QUINTAL,
        description="Entered unit; quintal = 100 kg. Stored and returned in kg.",
        examples=["quintal"],
    )
    price_per_kg: Decimal = Field(gt=0, examples=["18.50"], description="INR per kg")
    district: str = Field(min_length=1, max_length=96, examples=["Nashik"])
    pickup_date: date = Field(examples=["2026-12-15"])
    harvest_lot_id: int | None = Field(
        default=None,
        gt=0,
        description=(
            "Optional harvest lot to allocate this listing's quantity from. The lot must "
            "be one of the farmer's own and for the same crop; overdraw is a 409."
        ),
    )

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

    @model_validator(mode="after")
    def check_ranges(self) -> "ListingCreate":
        quantity_kg = to_kg(self.quantity, QuantityUnit(self.unit))
        if quantity_kg > MAX_QUANTITY_KG:
            raise ValueError(f"quantity exceeds maximum of {MAX_QUANTITY_KG} kg")
        if self.price_per_kg > MAX_PRICE_PER_KG:
            raise ValueError(f"price_per_kg exceeds maximum of {MAX_PRICE_PER_KG}")
        if self.price_per_kg.as_tuple().exponent < -2:
            raise ValueError("price_per_kg supports at most 2 decimal places")
        # Quantities below 1 gram are not meaningful in this marketplace.
        if (quantity_kg * 1000) % 1 != 0:
            raise ValueError("quantity supports at most 3 decimal places (grams)")
        return self

    @property
    def quantity_kg(self) -> Decimal:
        return to_kg(self.quantity, QuantityUnit(self.unit))


class ListingUpdate(BaseModel):
    """Partial update. Omitted fields are left unchanged.

    ``quantity``/``unit`` may only be lowered to the quantity still available
    (stock reservations arrive in Phase 3; until then that is the full quantity).
    """

    grade: CropGrade | None = None
    quantity: Decimal | None = Field(default=None, gt=0)
    unit: QuantityUnit | None = None
    price_per_kg: Decimal | None = Field(default=None, gt=0)
    district: str | None = Field(default=None, min_length=1, max_length=96)
    pickup_date: date | None = None
    harvest_lot_id: int | None = Field(default=None, gt=0)

    @field_validator("unit", mode="before")
    @classmethod
    def normalise_unit(cls, value: object) -> object:
        if isinstance(value, str):
            return parse_unit(value)
        return value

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
    def require_at_least_one_field(self) -> "ListingUpdate":
        if not self.model_fields_set:
            raise ValueError("provide at least one field to update")
        if self.quantity is not None and self.unit is None:
            raise ValueError("quantity requires the unit it is expressed in (kg or quintal)")
        return self


class ListingRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    farmer_id: int
    crop: str
    grade: CropGrade
    district: str
    quantity_kg: Qty = Field(description="Total listed quantity in kg")
    available_kg: Qty = Field(description="Quantity still available for new orders, in kg")
    input_quantity: Qty = Field(description="Quantity exactly as the farmer entered it")
    input_unit: QuantityUnit
    price_per_kg: Money = Field(description="INR per kg")
    pickup_date: date
    status: ListingStatus
    closed_at: datetime | None
    created_at: datetime
    updated_at: datetime
    harvest_lot_id: int | None = Field(
        default=None, description="Harvest lot this listing was created from"
    )
    allocated_kg: Qty = Field(
        default=Decimal(0),
        description=(
            "Quantity the listing currently reserves from its harvest lot "
            "(0 for unlinked listings and for closed listings, whose stock is released)"
        ),
    )


class ListingPage(BaseModel):
    items: list[ListingRead]
    total: int
    limit: int
    offset: int


class ListingClosed(BaseModel):
    id: int
    status: ListingStatus
    closed_at: datetime
