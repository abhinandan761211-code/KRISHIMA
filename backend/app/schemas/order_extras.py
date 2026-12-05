"""Pydantic schemas for pickup details, buyer receipts and order issues (Phase 8A).

Instants are timezone-aware ``datetime``s (the API stores and returns UTC; clients
render them in India time). Kilograms use ``Decimal`` and serialise as strings, like
every other quantity in the project.
"""

from datetime import datetime
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, field_validator, model_validator

from app.core.order_extras import IssueCategory, IssueStatus

# Kilograms serialise as strings, like every other quantity in the project.
Qty = Annotated[Decimal, PlainSerializer(lambda v: format(v, "f"), return_type=str)]


class PickupDetailsWrite(BaseModel):
    """The farmer sets or edits the pickup arrangement for a confirmed order.

    Either pick a **saved address** (``saved_address_id``) or type the address by hand.
    When an id is given, the address and contact note are copied from it onto the order;
    manual entry stays available and is the default.
    """

    pickup_from: datetime = Field(description="Start of the pickup window (ISO instant)")
    pickup_to: datetime = Field(description="End of the pickup window (ISO instant)")
    # Required for manual entry; optional when ``saved_address_id`` is supplied.
    address: str | None = Field(
        default=None, min_length=3, max_length=240, examples=["Gate 2, Bhosari mandi, Nashik"]
    )
    contact_note: str | None = Field(default=None, max_length=240, examples=["Call on arrival"])
    # Phase 33: copy this saved address onto the order instead of typing one.
    saved_address_id: int | None = Field(default=None, gt=0)

    @field_validator("address")
    @classmethod
    def strip_address(cls, value: str | None) -> str | None:
        if value is None:
            return None
        text = value.strip()
        if len(text) < 3:
            raise ValueError("address must be at least 3 characters")
        return text

    @field_validator("contact_note")
    @classmethod
    def strip_note(cls, value: str | None) -> str | None:
        if value is None:
            return None
        text = value.strip()
        return text or None

    @model_validator(mode="after")
    def window_valid(self) -> "PickupDetailsWrite":
        if self.pickup_to <= self.pickup_from:
            raise ValueError("pickup_to must be after pickup_from")
        return self


class PickupDetailsRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    order_id: int
    farmer_id: int
    pickup_from: datetime
    pickup_to: datetime
    address: str
    contact_note: str | None
    created_at: datetime
    updated_at: datetime


class ReceiptWrite(BaseModel):
    """The buyer confirms the goods arrived. Optional short note."""

    note: str | None = Field(default=None, max_length=240)

    @field_validator("note")
    @classmethod
    def strip_note(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip() or None


class ReceiptRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    order_id: int
    buyer_id: int
    confirmed_at: datetime
    note: str | None


class IssueCreate(BaseModel):
    """A buyer reports a problem with a confirmed or completed order."""

    category: IssueCategory
    description: str = Field(min_length=5, max_length=2000)
    # Required (and only allowed) for a short-quantity report.
    quantity_short_kg: Decimal | None = Field(default=None, gt=0)

    @field_validator("description")
    @classmethod
    def strip_description(cls, value: str) -> str:
        text = value.strip()
        if len(text) < 5:
            raise ValueError("description must be at least 5 characters")
        return text


class IssueRespond(BaseModel):
    """The farmer's one reply to an issue."""

    response: str = Field(min_length=2, max_length=2000)

    @field_validator("response")
    @classmethod
    def strip_response(cls, value: str) -> str:
        text = value.strip()
        if len(text) < 2:
            raise ValueError("response must be at least 2 characters")
        return text


class IssueRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    order_id: int
    buyer_id: int
    farmer_id: int
    category: IssueCategory
    description: str
    quantity_short_kg: Qty | None
    status: IssueStatus
    response: str | None
    responded_by: int | None
    responded_at: datetime | None
    closed_by: int | None
    closed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class IssuePage(BaseModel):
    items: list[IssueRead]
    total: int
    limit: int
    offset: int


__all__ = [
    "IssueCreate",
    "IssuePage",
    "IssueRead",
    "IssueRespond",
    "PickupDetailsRead",
    "PickupDetailsWrite",
    "ReceiptRead",
    "ReceiptWrite",
]
