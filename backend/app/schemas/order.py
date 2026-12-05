"""Pydantic schemas for orders and shipments (Phase 3, extended in Phase 8A).

Quantities are kg and money is INR; both use ``Decimal`` and serialise as strings.
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, field_validator, model_validator

from app.core.order_status import CancelledBy, OrderStatus, ShipmentStatus
from app.core.delivery import PROOF_NOTE_MAX_LENGTH
from app.core.units import QuantityUnit, parse_unit, to_kg
from app.schemas.delivery import ProofRead
from app.schemas.order_extras import IssueRead, PickupDetailsRead, ReceiptRead
from app.schemas.payment import PaymentRead

Qty = Annotated[Decimal, PlainSerializer(lambda v: format(v, "f"), return_type=str)]
Money = Annotated[
    Decimal, PlainSerializer(lambda v: format(v.quantize(Decimal("0.01")), "f"), return_type=str)
]


class OrderCreate(BaseModel):
    """A buyer/retailer requests a quantity from a listing.

    The quantity is normalised to kg and the listing's current price is snapshotted.
    Requesting does **not** reserve stock; only farmer confirmation does.

    ``idempotency_key`` makes the request safe to retry: sending the same key again
    returns the **same order** instead of creating a second one. The key is unique
    per buyer, so one buyer's key can never collide with another's.
    """

    listing_id: int = Field(gt=0)
    quantity: Decimal = Field(gt=0, examples=[300])
    unit: QuantityUnit = Field(default=QuantityUnit.KG, examples=["kg"])
    idempotency_key: str | None = Field(
        default=None,
        min_length=8,
        max_length=64,
        examples=["9f1c2c8e-1b7e-4d4e-9a0f-2c3b4d5e6f70"],
        description=(
            "Optional client-generated key (8-64 chars). Resending the same key "
            "returns the order created by the first request."
        ),
    )

    @field_validator("idempotency_key")
    @classmethod
    def validate_key(cls, value: str | None) -> str | None:
        if value is None:
            return None
        key = value.strip()
        if not key:
            return None
        if not 8 <= len(key) <= 64:
            raise ValueError("idempotency_key must be between 8 and 64 characters")
        # Printable ASCII only: no whitespace, quotes or control characters.
        if not all(32 <= ord(ch) < 127 and not ch.isspace() for ch in key):
            raise ValueError("idempotency_key must use printable ASCII without spaces")
        return key

    @field_validator("unit", mode="before")
    @classmethod
    def normalise_unit(cls, value: object) -> object:
        if isinstance(value, str):
            return parse_unit(value)
        return value

    @model_validator(mode="after")
    def check_precision(self) -> "OrderCreate":
        quantity_kg = to_kg(self.quantity, QuantityUnit(self.unit))
        if (quantity_kg * 1000) % 1 != 0:
            raise ValueError("quantity supports at most 3 decimal places (grams)")
        return self

    @property
    def quantity_kg(self) -> Decimal:
        return to_kg(self.quantity, QuantityUnit(self.unit))


class OrderStatusEntry(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    from_status: str | None
    to_status: str
    actor_id: int
    actor_role: str
    created_at: datetime


class ShipmentEventEntry(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    from_status: str | None
    to_status: str
    actor_id: int
    actor_role: str
    created_at: datetime


class ShipmentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    order_id: int
    transporter_id: int
    assigned_by: int
    status: ShipmentStatus
    assigned_at: datetime
    picked_up_at: datetime | None
    in_transit_at: datetime | None
    delivered_at: datetime | None
    cancelled_at: datetime | None

    # Phase 32: the vehicle carrying this shipment, if one was assigned. These are the
    # values **snapshotted at assignment**, so they stay correct on a completed shipment
    # even if the vehicle is later edited or paused. Visible to the farmer, the buyer and
    # the assigned transporter, who all read this schema.
    vehicle_id: int | None = None
    vehicle_registration_number: str | None = None
    vehicle_type: str | None = None
    vehicle_capacity_kg: Decimal | None = None
    vehicle_assigned_at: datetime | None = None


class OrderRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    listing_id: int
    farmer_id: int
    buyer_id: int
    crop: str
    grade: str | None = None
    district: str
    quantity_kg: Qty
    price_per_kg: Money
    total_amount: Money
    status: OrderStatus
    requested_at: datetime
    confirmed_at: datetime | None
    cancelled_at: datetime | None
    cancelled_by: CancelledBy | None
    completed_at: datetime | None
    updated_at: datetime
    shipment: ShipmentRead | None = None
    # Date-only booking value (``YYYY-MM-DD``), never shifted by a timezone.
    pickup_date: date | None = None

    # --- presentation aids for the mobile pilot (derived, never stored) ---
    # The caller's relationship to this order, so the UI can show the actions that
    # role may actually take. ``None`` for a transporter reading an order.
    viewer_role: str | None = None
    # The single next action the signed-in role can take (see ``next_action_for``).
    next_action: str | None = None
    # Stock still available on the order's listing, in kg (None if unreadable).
    available_kg: Qty | None = None
    # Listing total in kg, for the "available of total" line (None if unreadable).
    listing_quantity_kg: Qty | None = None
    # Manual-payment status (Phase 10) for a party to the sale (farmer or buyer).
    # "unpaid" when no payment row exists yet; None for a non-party (e.g. transporter).
    payment_status: str | None = None


class OrderDetail(OrderRead):
    history: list[OrderStatusEntry] = Field(default_factory=list)
    shipment_history: list[ShipmentEventEntry] = Field(default_factory=list)
    # --- Phase 8A ---
    # The buyer's receipt, once confirmed (None before). Distinct from the shipment's
    # ``delivered`` event so the timeline can show who did what.
    receipt: ReceiptRead | None = None
    # Set by the farmer; shown in full to the farmer and assigned transporter, and
    # as the scheduled window to the buyer.
    pickup_details: PickupDetailsRead | None = None
    # Every issue reported on this order, newest first (buyer or owning farmer).
    issues: list[IssueRead] = Field(default_factory=list)
    # --- Phase 10 ---
    # Manual payment state and the amounts both sides agree on. Present even before
    # anything was recorded (``status: "unpaid"``), so the screen never guesses.
    payment: PaymentRead | None = None
    # --- Phase 11 ---
    # Delivery proof attached by the transporter at the delivered step (optional).
    delivery_proof: ProofRead | None = None


class OrderCounts(BaseModel):
    """What needs a farmer's attention, counted in SQL."""

    pending: int = Field(description="Requested orders waiting for confirmation")
    to_assign: int = Field(description="Confirmed orders with no transporter yet")


class OrderPage(BaseModel):
    items: list[OrderRead]
    total: int
    limit: int
    offset: int
    # Present on ``/orders/received``: what needs this farmer right now. Sent with
    # the list so the dashboard needs one round trip, not two (on a mobile link to
    # a pooled database every extra round trip is visible to the user).
    counts: OrderCounts | None = None
    # Orders with a live (open or responded) issue, so the list can flag them without
    # a second request. The transporter does not see issues, so it stays empty there.
    issue_counts: dict[int, int] = Field(default_factory=dict)


class TransporterAssign(BaseModel):
    transporter_id: int = Field(gt=0)


class ShipmentStatusUpdate(BaseModel):
    """Move a shipment forward exactly one step.

    When stepping to ``delivered``, the transporter may add optional proof: a short note
    and/or one photo already uploaded to the proof bucket (see
    ``POST /shipments/{id}/proof/upload-url``). Both are ignored for other steps.
    """

    status: ShipmentStatus
    delivery_note: str | None = Field(default=None, max_length=PROOF_NOTE_MAX_LENGTH)
    proof_storage_path: str | None = Field(
        default=None,
        max_length=240,
        description="Storage path from the proof upload ticket (server-chosen)",
    )

    @field_validator("delivery_note")
    @classmethod
    def strip_note(cls, value: str | None) -> str | None:
        return (value or "").strip() or None


class ShipmentDetail(BaseModel):
    shipment: ShipmentRead
    order_id: int
    crop: str
    grade: str | None = None
    district: str
    quantity_kg: Qty
    pickup_date: date | None = None
    history: list[ShipmentEventEntry] = Field(default_factory=list)
    # The one legal next step for the assigned transporter, or None when terminal.
    next_status: ShipmentStatus | None = None
    # Payment status for the farmer reading a shipment (Phase 10); a transporter never
    # sees it. ``None`` when the caller is not a party to the sale.
    payment_status: str | None = None
    # --- Phase 8A ---
    # Full pickup details for the assigned transporter, once the farmer set them.
    pickup_details: PickupDetailsRead | None = None
    # True once the buyer confirmed receipt (the delivery event is separate).
    receipt_confirmed_at: datetime | None = None
    # --- Phase 11 ---
    # Delivery proof attached by the transporter at the delivered step (optional).
    delivery_proof: ProofRead | None = None
