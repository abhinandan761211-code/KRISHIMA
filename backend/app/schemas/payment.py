"""Pydantic schemas for manual payment tracking (Phase 10).

Money uses ``Decimal`` and serialises as a string with two decimals, like every other
amount in the project. ``total_payable`` is ``None`` until the farmer agrees a delivery
charge, so the UI never shows a total that is not yet agreed.
"""

from datetime import datetime
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, field_validator

from app.core.payments import (
    REFERENCE_MAX_LENGTH,
    REFERENCE_MIN_LENGTH,
    PaymentMethod,
    PaymentStatus,
)

Money = Annotated[
    Decimal, PlainSerializer(lambda v: format(v.quantize(Decimal("0.01")), "f"), return_type=str)
]


class DeliveryChargeWrite(BaseModel):
    """The owning farmer agrees the delivery charge for one order."""

    delivery_charge: Decimal = Field(ge=0, le=Decimal("10000000"), examples=[350])

    @field_validator("delivery_charge")
    @classmethod
    def two_places(cls, value: Decimal) -> Decimal:
        if value.as_tuple().exponent < -2:  # type: ignore[operator]
            raise ValueError("delivery_charge supports at most 2 decimal places (paise)")
        return value


class PaymentSubmit(BaseModel):
    """The buyer records how they paid, outside the platform.

    ``expected_total`` is the total the buyer was looking at. The API refuses the
    submission when it no longer matches the current payable amount, so a charge that
    changed after the page loaded can never be paid against by mistake.
    """

    method: PaymentMethod
    # Optional at the schema level so a *pending* charge answers 409 ("the total is not
    # known yet") rather than a field-level 422. When the total is known, a missing or
    # stale value is refused with the current amount in the message.
    expected_total: Decimal | None = Field(
        default=None,
        gt=0,
        le=Decimal("100000000"),
        examples=[2350],
        description="The total the buyer saw (crop + agreed delivery charge)",
    )
    reference: str = Field(
        min_length=REFERENCE_MIN_LENGTH,
        max_length=REFERENCE_MAX_LENGTH,
        examples=["UTR 4429182736"],
        description="UPI reference, bank UTR, or a short note for cash.",
    )

    @field_validator("reference")
    @classmethod
    def strip_reference(cls, value: str) -> str:
        text = value.strip()
        if len(text) < REFERENCE_MIN_LENGTH:
            raise ValueError(
                f"reference must be at least {REFERENCE_MIN_LENGTH} characters"
            )
        return text


class PaymentEventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    event: str
    amount: Money | None
    reference: str | None
    method: str | None
    actor_id: int
    actor_role: str
    created_at: datetime


class PaymentRead(BaseModel):
    """The payment state of one order, plus the amounts both sides should agree on."""

    order_id: int
    produce_amount: Money = Field(description="The order's locked produce amount")
    delivery_charge: Money | None = Field(description="Agreed delivery charge, or null")
    total_payable: Money | None = Field(
        description="produce_amount + delivery_charge; null until the charge is agreed"
    )
    status: PaymentStatus
    amount_known: bool = Field(
        description="False while the delivery charge is pending; the total is unknown then"
    )
    method: str | None = None
    reference: str | None = None
    payment_locked: Money | None = Field(
        default=None, description="Total frozen when the payment reference was submitted"
    )
    submitted_at: datetime | None = None
    confirmed_at: datetime | None = None


class PaymentDetail(PaymentRead):
    events: list[PaymentEventRead] = Field(default_factory=list)


class ReviewRow(BaseModel):
    """One payment record a person must reconcile (read-only)."""

    order_id: int
    status: PaymentStatus
    reference: str | None = None
    method: str | None = None
    submitted_at: datetime | None = None
    reason: str
    produce_amount: Money
    delivery_charge: Money | None = None
    amount_known: bool
    total_payable: Money | None = None
    payment_locked: Money | None = None


class ReviewPage(BaseModel):
    count: int
    items: list[ReviewRow]


__all__ = [
    "DeliveryChargeWrite",
    "PaymentDetail",
    "PaymentEventRead",
    "PaymentRead",
    "PaymentSubmit",
    "ReviewPage",
    "ReviewRow",
]
