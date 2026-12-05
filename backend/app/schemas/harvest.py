"""Schemas for harvest lots (Phase 15).

Farmers record a quantity with a unit (``kg`` or ``quintal``); the API stores and returns
kilograms, keeping the entered quantity/unit for display. Quantities serialise as strings
(``Decimal``) like every other quantity in the project.
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, field_validator, model_validator

from app.core.harvest import NOTES_MAX_LENGTH, Grade
from app.core.units import QuantityUnit, parse_unit, to_kg

Qty = Annotated[Decimal, PlainSerializer(lambda v: format(v, "f"), return_type=str)]


class HarvestLotCreate(BaseModel):
    """Record a harvest against one of the farmer's own crop cycles."""

    cycle_id: int = Field(gt=0, examples=[1])
    grade: Grade
    quantity: Decimal = Field(gt=0, examples=[1000])
    unit: QuantityUnit = Field(
        default=QuantityUnit.KG,
        description="Entered unit; quintal = 100 kg. Stored and returned in kg.",
        examples=["kg"],
    )
    harvest_date: date = Field(examples=["2026-12-01"])
    notes: str | None = Field(default=None, max_length=NOTES_MAX_LENGTH)

    @field_validator("unit", mode="before")
    @classmethod
    def normalise_unit(cls, value: object) -> object:
        if isinstance(value, str):
            return parse_unit(value)
        return value

    @field_validator("notes")
    @classmethod
    def strip_notes(cls, value: str | None) -> str | None:
        return (value or "").strip() or None

    @model_validator(mode="after")
    def check_quantity(self) -> "HarvestLotCreate":
        quantity_kg = self.quantity_kg
        # Quantities below 1 gram are not meaningful in this marketplace.
        if (quantity_kg * 1000) % 1 != 0:
            raise ValueError("quantity supports at most 3 decimal places (grams)")
        return self

    @property
    def quantity_kg(self) -> Decimal:
        return to_kg(self.quantity, QuantityUnit(self.unit))


class HarvestLotRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    cycle_id: int
    farmer_id: int
    crop: str
    grade: Grade
    harvest_date: date
    quantity_kg: Qty = Field(description="Total harvested quantity in kg")
    available_kg: Qty = Field(
        description="Kg still free to list (not held by any live listing)"
    )
    allocated_kg: Qty = Field(description="Kg held by live listings")
    input_quantity: Qty = Field(description="Quantity exactly as the farmer entered it")
    input_unit: QuantityUnit
    notes: str | None
    created_at: datetime
    updated_at: datetime
    # Resolved for display so a lot card needs no extra lookups.
    farm_name: str | None = None
    variety: str | None = None


class HarvestLotPage(BaseModel):
    items: list[HarvestLotRead]
    total: int


__all__ = ["HarvestLotCreate", "HarvestLotPage", "HarvestLotRead"]
