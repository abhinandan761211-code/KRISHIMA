"""Schemas for saved addresses."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

PIN_CODE = Field(pattern=r"^[0-9]{6}$", examples=["422002"])
CONTACT = r"^[0-9+\-\s]{6,20}$"


class _AddressFields(BaseModel):
    label: str = Field(min_length=1, max_length=60, examples=["Home farm"])
    address: str = Field(min_length=3, max_length=240, examples=["Gate 2, Dindori road"])
    village_or_city: str = Field(min_length=1, max_length=120, examples=["Ozar"])
    district: str = Field(min_length=1, max_length=96, examples=["Nashik"])
    pin_code: str = Field(pattern=r"^[0-9]{6}$", examples=["422002"])
    contact_number: str | None = Field(
        default=None, pattern=CONTACT, examples=["+91 98765 43210"]
    )

    @field_validator("label", "address", "village_or_city")
    @classmethod
    def not_blank(cls, value: str) -> str:
        # A whitespace-only value passes min_length but must not reach the database.
        text = " ".join(value.split())
        if not text:
            raise ValueError("must not be blank")
        return text

    @field_validator("contact_number")
    @classmethod
    def clean_contact(cls, value: str | None) -> str | None:
        if value is None:
            return None
        text = value.strip()
        return text or None


class SavedAddressCreate(_AddressFields):
    pass


class SavedAddressUpdate(BaseModel):
    """Every field optional: only what is sent is changed."""

    label: str | None = Field(default=None, min_length=1, max_length=60)
    address: str | None = Field(default=None, min_length=3, max_length=240)
    village_or_city: str | None = Field(default=None, min_length=1, max_length=120)
    district: str | None = Field(default=None, min_length=1, max_length=96)
    pin_code: str | None = Field(default=None, pattern=r"^[0-9]{6}$")
    contact_number: str | None = Field(default=None, pattern=CONTACT)


class SavedAddressRead(_AddressFields):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    created_at: datetime
    updated_at: datetime
