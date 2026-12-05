"""Schemas for farms and crop cycles (Phase 13).

Areas serialise as strings (``Decimal``) like every quantity in the project. A farm is
returned with its typed area plus ``area_acres`` and the area currently committed to
planned or growing cycles, so the UI can show what is left without another request.
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, field_validator

from app.core.farm import AreaUnit, CropStatus

Area = Annotated[Decimal, PlainSerializer(lambda v: format(v, "f"), return_type=str)]
Acres = Annotated[
    Decimal, PlainSerializer(lambda v: format(v.quantize(Decimal("0.0001")), "f"), return_type=str)
]


# --- farms ------------------------------------------------------------------


class FarmWrite(BaseModel):
    name: str = Field(min_length=2, max_length=120, examples=["Bhosari farm"])
    village: str = Field(min_length=1, max_length=120, examples=["Bhosari"])
    district: str = Field(min_length=1, max_length=96, examples=["Nashik"])
    area: Decimal = Field(gt=0, le=Decimal("99999999"), examples=[5.5])
    area_unit: AreaUnit = Field(default=AreaUnit.ACRES, examples=["acres"])

    @field_validator("name", "village", "district")
    @classmethod
    def strip(cls, value: str) -> str:
        text = " ".join(value.split())
        if not text:
            raise ValueError("must not be blank")
        return text

    @field_validator("area")
    @classmethod
    def three_places(cls, value: Decimal) -> Decimal:
        if value.as_tuple().exponent < -3:  # type: ignore[operator]
            raise ValueError("area supports at most 3 decimal places")
        return value


class FarmUpdate(BaseModel):
    """All fields optional; omitted fields are left unchanged."""

    name: str | None = Field(default=None, min_length=2, max_length=120)
    village: str | None = Field(default=None, min_length=1, max_length=120)
    district: str | None = Field(default=None, min_length=1, max_length=96)
    area: Decimal | None = Field(default=None, gt=0, le=Decimal("99999999"))
    area_unit: AreaUnit | None = None

    @field_validator("name", "village", "district")
    @classmethod
    def strip(cls, value: str | None) -> str | None:
        if value is None:
            return None
        text = " ".join(value.split())
        if not text:
            raise ValueError("must not be blank")
        return text

    @field_validator("area")
    @classmethod
    def three_places(cls, value: Decimal | None) -> Decimal | None:
        if value is not None and value.as_tuple().exponent < -2 and value.as_tuple().exponent < -3:  # type: ignore[operator]
            raise ValueError("area supports at most 3 decimal places")
        return value


class FarmRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    village: str
    district: str
    area: Area
    area_unit: str
    area_acres: Acres
    # Acres under planned or growing cycles (harvested land is free again).
    used_acres: Acres = Decimal("0.0000")
    live_crop_count: int = 0


# --- crop cycles ------------------------------------------------------------


class CycleWrite(BaseModel):
    crop: str = Field(min_length=2, max_length=64, examples=["onion"])
    variety: str | None = Field(default=None, max_length=120, examples=["Nashik red"])
    sowing_date: date = Field(examples=["2026-11-15"])
    expected_harvest_date: date | None = Field(default=None, examples=["2027-02-20"])
    status: CropStatus = CropStatus.PLANNED
    actual_harvest_date: date | None = Field(default=None, examples=["2027-02-24"])
    area: Decimal = Field(gt=0, le=Decimal("99999999"), examples=[2])

    @field_validator("variety")
    @classmethod
    def strip_variety(cls, value: str | None) -> str | None:
        return " ".join((value or "").split()) or None

    @field_validator("area")
    @classmethod
    def three_places(cls, value: Decimal) -> Decimal:
        if value.as_tuple().exponent < -3:  # type: ignore[operator]
            raise ValueError("area supports at most 3 decimal places")
        return value


class CycleUpdate(BaseModel):
    """Edit a cycle or move its status. Omitted fields are unchanged."""

    crop: str | None = Field(default=None, min_length=2, max_length=64)
    variety: str | None = Field(default=None, max_length=120)
    expected_harvest_date: date | None = None
    status: CropStatus | None = None
    # Required (by the API) when moving to ``harvested``; defaults to today.
    actual_harvest_date: date | None = None


class CycleRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    farm_id: int
    crop: str
    variety: str | None
    sowing_date: date
    expected_harvest_date: date | None
    actual_harvest_date: date | None
    status: CropStatus
    area: Area
    area_acres: Acres
    created_at: datetime
    updated_at: datetime


class CyclePage(BaseModel):
    items: list[CycleRead]
    total: int


class FarmWithCycles(FarmRead):
    cycles: list[CycleRead] = Field(default_factory=list)
    live_area_acres: Acres = Decimal("0.0000")


__all__ = [
    "CyclePage",
    "CycleRead",
    "CycleUpdate",
    "CycleWrite",
    "FarmRead",
    "FarmUpdate",
    "FarmWithCycles",
    "FarmWrite",
]
