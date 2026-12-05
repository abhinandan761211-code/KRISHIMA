"""Schemas for soil health records (Phase 16).

Nutrient values serialise as decimal strings (like every quantity in the project) and keep
the unit printed on the report beside them. A partial report is valid: send only the fields
the report actually has. ``latest`` on the list response marks the newest test per farm.
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, field_validator, model_validator

from app.core.soil import (
    LAB_NAME_MAX_LENGTH,
    NOTES_MAX_LENGTH,
    REFERENCE_MAX_LENGTH,
    UNIT_MAX_LENGTH,
    normalise_nutrient,
    normalise_ph,
    normalise_unit,
)

Amount = Annotated[Decimal, PlainSerializer(lambda v: format(v, "f"), return_type=str)]


class _SoilFields(BaseModel):
    """The measurement fields shared by create and read."""

    sample_date: date = Field(examples=["2026-11-20"])
    lab_name: str | None = Field(default=None, max_length=LAB_NAME_MAX_LENGTH)
    reference: str | None = Field(
        default=None,
        max_length=REFERENCE_MAX_LENGTH,
        description="Soil Health Card number or lab report reference, as printed",
    )
    ph: Decimal | None = Field(default=None, description="pH, 0–14")
    nitrogen: Decimal | None = Field(default=None, description="Value as printed on the report")
    nitrogen_unit: str | None = Field(default=None, max_length=UNIT_MAX_LENGTH, examples=["kg/ha"])
    phosphorus: Decimal | None = None
    phosphorus_unit: str | None = Field(default=None, max_length=UNIT_MAX_LENGTH, examples=["kg/ha"])
    potassium: Decimal | None = None
    potassium_unit: str | None = Field(default=None, max_length=UNIT_MAX_LENGTH, examples=["kg/ha"])
    notes: str | None = Field(default=None, max_length=NOTES_MAX_LENGTH)

    @field_validator("lab_name", "reference", "notes")
    @classmethod
    def strip_text(cls, value: str | None) -> str | None:
        return " ".join((value or "").split()) or None

    @field_validator("nitrogen_unit", "phosphorus_unit", "potassium_unit", mode="before")
    @classmethod
    def strip_unit(cls, value: object) -> object:
        return normalise_unit(value) if isinstance(value, str) else value

    @field_validator("ph")
    @classmethod
    def valid_ph(cls, value: Decimal | None) -> Decimal | None:
        if value is None:
            return None
        try:
            return normalise_ph(value)
        except ValueError as exc:
            raise ValueError(str(exc)) from exc

    @field_validator("nitrogen", "phosphorus", "potassium")
    @classmethod
    def valid_nutrient(cls, value: Decimal | None, info) -> Decimal | None:
        if value is None:
            return None
        try:
            return normalise_nutrient(value, info.field_name)
        except ValueError as exc:
            raise ValueError(str(exc)) from exc

    @model_validator(mode="after")
    def units_and_presence(self) -> "_SoilFields":
        # A nutrient value needs the unit printed beside it; a unit alone means nothing.
        for nutrient in ("nitrogen", "phosphorus", "potassium"):
            value = getattr(self, nutrient)
            unit = getattr(self, f"{nutrient}_unit")
            if value is not None and unit is None:
                raise ValueError(f"{nutrient}_unit is required when {nutrient} is given")
            if unit is not None and value is None:
                raise ValueError(f"{nutrient} is required when {nutrient}_unit is given")
        # A report is only a report if it says something.
        if all(
            getattr(self, f) is None
            for f in ("ph", "nitrogen", "phosphorus", "potassium")
        ) and self.notes is None:
            raise ValueError("record at least one measurement (pH or a nutrient) or a note")
        return self


class SoilTestCreate(_SoilFields):
    """One lab soil test for one of the farmer's own farms. Partial reports are valid."""

    farm_id: int = Field(gt=0, examples=[1])


class SoilTestRead(_SoilFields):
    model_config = ConfigDict(from_attributes=True)

    id: int
    farm_id: int
    farmer_id: int
    ph: Amount | None = None
    nitrogen: Amount | None = None
    phosphorus: Amount | None = None
    potassium: Amount | None = None
    created_at: datetime
    updated_at: datetime
    # True for the newest test of the farm it belongs to.
    latest: bool = False
    # --- optional report attachment ---
    has_attachment: bool = False
    attachment_mime: str | None = None
    attachment_size: int | None = None
    attachment_uploaded_at: datetime | None = None


class SoilTestPage(BaseModel):
    items: list[SoilTestRead]
    total: int


class SoilReportUploadTicket(BaseModel):
    """Everything the browser needs to PUT the file straight to storage."""

    upload_url: str
    storage_path: str
    mime_type: str
    max_bytes: int
    expires_in: int


class SoilReportUploadRequest(BaseModel):
    mime_type: str = Field(
        min_length=3,
        max_length=64,
        description="Declared type of the file about to be uploaded: application/pdf, image/jpeg or image/png",
        examples=["application/pdf"],
    )


class SoilReportAttach(BaseModel):
    storage_path: str = Field(min_length=1, max_length=512)


class SoilReportRead(BaseModel):
    """A short-lived link to the stored report."""

    url: str
    mime_type: str | None
    size_bytes: int | None
    expires_in: int


__all__ = [
    "SoilReportAttach",
    "SoilReportRead",
    "SoilReportUploadRequest",
    "SoilReportUploadTicket",
    "SoilTestCreate",
    "SoilTestPage",
    "SoilTestRead",
]
