"""Schemas for the Hindi voice-to-listing draft (Phase 6A).

A draft is a set of **suggestions**. The Farmer reviews them in the existing listing
form and publishing still goes through ``POST /api/v1/listings``.
"""

from pydantic import BaseModel, Field


class VoiceDraftSuggestion(BaseModel):
    """Validated fields, ready to pre-fill the listing form."""

    crop: str | None = Field(default=None, description="Catalogue crop slug")
    grade: str | None = Field(default=None, description="A, B or C")
    quantity: str | None = Field(default=None, description="Quantity as stated")
    unit: str | None = Field(default=None, description="'kg' or 'quintal'")
    quantity_kg: str | None = Field(default=None, description="Converted to kg")
    price_per_kg: str | None = Field(default=None, description="Converted to INR per kg")
    price_entered: str | None = Field(default=None, description="Price as stated")
    price_entered_unit: str | None = Field(default=None, description="Unit of the stated price")
    district: str | None = Field(default=None, description="Catalogue district slug")
    pickup_date: str | None = Field(default=None, description="ISO date, when explicit")


class VoiceDraftResponse(BaseModel):
    transcript: str
    provider: str
    language: str
    suggestions: VoiceDraftSuggestion
    # Field names the Farmer must resolve before publishing.
    missing: list[str]
    ambiguous: list[str]
    notes: list[str]
    audio: dict[str, str | float | None]
