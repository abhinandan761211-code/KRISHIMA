"""Payloads for crop-listing photos and buyer offers on listings (Sell My Crops).

Money serialises as a string (``"18.50"``) and quantities are kilograms, matching the rest of
the marketplace. Dates are date-only strings.
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, field_validator

from app.core.listing_offer import (
    ListingCounterStatus,
    ListingOfferStatus,
)
from app.core.units import QuantityUnit, parse_unit

Qty = Annotated[Decimal, PlainSerializer(lambda v: format(v, "f"), return_type=str)]
Money = Annotated[
    Decimal,
    PlainSerializer(lambda v: format(v.quantize(Decimal("0.01")), "f"), return_type=str),
]


# --- listing photos -----------------------------------------------------------


class PhotoUploadRequest(BaseModel):
    mime_type: Literal["image/jpeg", "image/png", "image/webp"] = Field(
        examples=["image/jpeg"], description="The image type the browser will upload"
    )


class PhotoUploadTicket(BaseModel):
    upload_url: str = Field(description="Signed PUT URL; upload the file here directly")
    storage_path: str = Field(description="Pass this back in the attach request")
    expires_in: int
    max_bytes: int
    mime_type: str


class PhotoAttachRequest(BaseModel):
    storage_path: str = Field(min_length=1, max_length=240)


class ListingPhotoRead(BaseModel):
    id: int
    listing_id: int
    position: int
    mime_type: str
    size_bytes: int
    created_at: datetime
    # Short-lived signed URL, or null when storage is not configured on this server.
    url: str | None = None
    expires_in: int | None = None


# --- listing offers -----------------------------------------------------------


class ListingOfferCreate(BaseModel):
    quantity: Decimal = Field(gt=0, examples=[20])
    unit: QuantityUnit = Field(default=QuantityUnit.QUINTAL)
    price_per_kg: Money = Field(gt=0, examples=["16.00"], description="INR per kg you offer")
    message: str | None = Field(default=None, max_length=1000)

    @field_validator("unit", mode="before")
    @classmethod
    def normalise_unit(cls, value: object) -> object:
        if isinstance(value, str):
            return parse_unit(value)
        return value


class ListingOfferRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    listing_id: int
    buyer_id: int
    farmer_id: int
    quantity_kg: Qty
    price_per_kg: Money
    status: ListingOfferStatus
    message: str | None
    decided_at: datetime | None
    decided_by: int | None
    created_at: datetime
    updated_at: datetime
    # Display enrichment.
    crop: str | None = None
    grade: str | None = None
    district: str | None = None
    pickup_date: date | None = None
    listing_price_per_kg: Money | None = None
    buyer_name: str | None = None


class ListingOfferPage(BaseModel):
    items: list[ListingOfferRead]
    total: int


class ListingCounterCreate(BaseModel):
    price_per_kg: Money = Field(gt=0, examples=["17.50"], description="INR per kg you propose")
    message: str | None = Field(default=None, max_length=1000)


class ListingCounterRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    offer_id: int
    listing_id: int
    farmer_id: int
    buyer_id: int
    original_price_per_kg: Money
    proposed_price_per_kg: Money
    quantity_kg: Qty
    message: str | None
    status: ListingCounterStatus
    decided_at: datetime | None
    decided_by: int | None
    agreed_offer_id: int | None
    created_at: datetime
    updated_at: datetime


class ListingCounterPage(BaseModel):
    items: list[ListingCounterRead]
    total: int


class ListingOfferAccepted(BaseModel):
    """The order an accepted listing offer produced."""

    offer: ListingOfferRead
    order_id: int
    order_status: str


class ListingCounterResponded(BaseModel):
    counter: ListingCounterRead
    offer: ListingOfferRead
