"""Schemas for transporter vehicles."""

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, field_validator

# Capacity in kg, serialised as a fixed 3-decimal string like other quantities.
Kg = Annotated[
    Decimal,
    PlainSerializer(lambda v: format(Decimal(v).normalize(), "f"), return_type=str),
]

VehicleType = Literal["truck", "tempo", "tractor_trolley", "pickup", "van", "other"]


class VehicleCreate(BaseModel):
    registration_number: str = Field(min_length=3, max_length=24, examples=["MH15 AB 1234"])
    vehicle_type: VehicleType = Field(examples=["truck"])
    capacity_kg: Decimal = Field(gt=0, examples=["800"])

    @field_validator("registration_number")
    @classmethod
    def clean_registration(cls, value: str) -> str:
        value = " ".join(value.upper().split())
        if len(value) < 3:
            raise ValueError("registration_number must be at least 3 characters")
        return value


class VehicleUpdate(BaseModel):
    """Edit or pause a vehicle. Every field is optional; omitting one leaves it unchanged."""

    registration_number: str | None = Field(default=None, min_length=3, max_length=24)
    vehicle_type: VehicleType | None = None
    capacity_kg: Decimal | None = Field(default=None, gt=0)
    # Pausing keeps the vehicle in the fleet but makes it unassignable.
    is_active: bool | None = None

    @field_validator("registration_number")
    @classmethod
    def clean_registration(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = " ".join(value.upper().split())
        if len(value) < 3:
            raise ValueError("registration_number must be at least 3 characters")
        return value


class VehicleRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    transporter_id: int
    registration_number: str
    vehicle_type: str
    capacity_kg: Kg
    is_active: bool
    created_at: datetime
    updated_at: datetime


class VehicleAssignmentCreate(BaseModel):
    """Link one of the transporter's own active vehicles to their shipment."""

    vehicle_id: int = Field(gt=0)
