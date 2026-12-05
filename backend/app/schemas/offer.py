"""Schemas for farmer offers (Phase 20).

An offer proposes a quantity (entered kg or quintals, stored in kg) at a price per kg,
against one of the farmer's own listings. The buyer's request gives an upper bound for
both, which the API enforces.
"""

from datetime import datetime
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, field_validator

from app.core.offer import CounterStatus, OfferStatus
from app.core.units import QuantityUnit, parse_unit, to_kg
from app.schemas.order import OrderRead

Qty = Annotated[Decimal, PlainSerializer(lambda v: format(v, "f"), return_type=str)]
Money = Annotated[
    Decimal, PlainSerializer(lambda v: format(v.quantize(Decimal("0.01")), "f"), return_type=str)
]


class OfferCreate(BaseModel):
    """Send an offer from one of the farmer's own active listings."""

    listing_id: int = Field(gt=0, examples=[1])
    quantity: Decimal = Field(gt=0, examples=[10])
    unit: QuantityUnit = Field(
        default=QuantityUnit.QUINTAL,
        description="Entered unit; quintal = 100 kg. Stored and returned in kg.",
        examples=["quintal"],
    )
    price_per_kg: Decimal = Field(
        gt=0, examples=["18.00"], description="Your asking price, INR per kg"
    )
    message: str | None = Field(default=None, max_length=500)

    @field_validator("unit", mode="before")
    @classmethod
    def normalise_unit(cls, value: object) -> object:
        if isinstance(value, str):
            return parse_unit(value)
        return value

    @field_validator("message")
    @classmethod
    def strip_message(cls, value: str | None) -> str | None:
        return " ".join((value or "").split()) or None

    @property
    def quantity_kg(self) -> Decimal:
        return to_kg(self.quantity, QuantityUnit(self.unit))


class OfferRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    request_id: int
    farmer_id: int
    listing_id: int
    district: str
    quantity_kg: Qty
    price_per_kg: Money
    status: OfferStatus
    message: str | None
    decided_at: datetime | None
    created_at: datetime
    updated_at: datetime
    # Resolved for display so one card needs no extra lookups.
    farmer_name: str | None = None
    crop: str | None = None
    grade: str | None = None
    pickup_date: str | None = None
    # Buyer's posted limits, repeated so the UI can explain a rejection without the request.
    request_quantity_kg: Qty | None = None
    request_max_price_per_kg: Money | None = None
    # The counter-offer whose agreement produced this offer, if any. A farmer's UI uses it to
    # show that this revised offer is now waiting for the buyer to accept.
    countered_from: int | None = None


class OfferPage(BaseModel):
    items: list[OfferRead]
    total: int


class OrderCreatedResponse(BaseModel):
    """The confirmed order created by accepting an offer, plus the accepted offer."""

    order: OrderRead
    offer: OfferRead


class CounterCreate(BaseModel):
    """Buyer proposes a revised price for a pending offer. Price-only: no quantity."""

    price_per_kg: Decimal = Field(
        gt=0, examples=["17.50"], description="Your proposed price, INR per kg"
    )
    message: str | None = Field(default=None, max_length=500)

    @field_validator("message")
    @classmethod
    def strip_message(cls, value: str | None) -> str | None:
        return " ".join((value or "").split()) or None


class CounterRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    offer_id: int
    request_id: int
    buyer_id: int
    farmer_id: int
    # Both rates are kept: what the farmer asked, and what the buyer proposed.
    original_price_per_kg: Money
    proposed_price_per_kg: Money
    quantity_kg: Qty
    message: str | None
    status: CounterStatus
    decided_at: datetime | None
    agreed_offer_id: int | None
    created_at: datetime
    # Resolved for display.
    farmer_name: str | None = None
    crop: str | None = None
    district: str | None = None
    request_max_price_per_kg: Money | None = None


class CounterPage(BaseModel):
    items: list[CounterRead]
    total: int


class CounterRespondedResponse(BaseModel):
    """The counter and the offer it left in place: the new pending one (agree) or the
    revived original (decline)."""

    counter: CounterRead
    offer: OfferRead


__all__ = [
    "CounterCreate",
    "CounterPage",
    "CounterRead",
    "CounterRespondedResponse",
    "OfferCreate",
    "OfferPage",
    "OfferRead",
    "OrderCreatedResponse",
]
