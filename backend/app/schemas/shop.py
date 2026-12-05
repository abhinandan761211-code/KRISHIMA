"""Shop and product payloads (Phase 24).

Prices are INR per one selling unit and serialise as strings (``"450.00"``), like every other
money field in the API. Stock is a whole number of selling units. Districts go through the
same normaliser and allow-list as listings and purchase requests.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, field_validator, model_validator

from app.core.crops import SUPPORTED_DISTRICTS, normalize_district
from app.core.shop import (
    DESCRIPTION_MAX,
    MAX_LOW_STOCK_THRESHOLD,
    PRODUCT_CATEGORIES,
    PRODUCT_NAME_MAX,
    PRODUCT_STATUSES,
    SHOP_NAME_MAX,
    UNIT_LABEL_MAX,
    ProductCategory,
    ProductStatus,
)
from app.core.storefront import (
    BATCH_NUMBER_MAX,
    DAYS,
    MAX_BATCH_UNITS,
    OPENING_HOURS_NOTE_MAX,
    PAYMENT_MODES,
    SHOP_ADDRESS_MAX,
    SHOP_CONTACT_PHONE_MAX,
    PaymentMode,
)

Money = Annotated[
    Decimal,
    PlainSerializer(lambda v: format(v, "f"), return_type=str),
    Field(gt=0, examples=["450.00"], description="INR per selling unit"),
]


def _district(value: str) -> str:
    district = normalize_district(value)
    if district not in SUPPORTED_DISTRICTS:
        raise ValueError(f"unsupported district {value!r}; see GET /api/v1/listings/districts")
    return district


def _single_line(value: str) -> str:
    return " ".join(value.split())


_TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def _validate_opening_hours(
    value: dict[str, dict[str, object]] | None,
) -> dict[str, dict[str, object]] | None:
    """Check a day map: known days only, and each day either closed or open<close.

    Normalised order of days is applied on read, not here — the stored map keeps what was
    sent so an edit round-trips exactly.
    """
    if value is None:
        return None
    if not value:
        return None
    cleaned: dict[str, dict[str, object]] = {}
    for day, hours in value.items():
        key = day.strip().lower()[:3]
        if key not in DAYS:
            raise ValueError(f"unknown day {day!r}; use one of: {', '.join(DAYS)}")
        if not isinstance(hours, dict):
            raise ValueError(f"hours for {key} must be an object")
        if hours.get("closed") is True:
            cleaned[key] = {"closed": True}
            continue
        opening = str(hours.get("open") or "")
        closing = str(hours.get("close") or "")
        if not _TIME.match(opening) or not _TIME.match(closing):
            raise ValueError(f"hours for {key} need open and close as HH:MM")
        if closing <= opening:
            raise ValueError(f"close must be after open on {key}")
        cleaned[key] = {"open": opening, "close": closing}
    return cleaned


# --- shop ---------------------------------------------------------------------


class ShopWrite(BaseModel):
    """Create or edit a shop. ``name`` and ``district`` are required on create and edit alike.

    The storefront profile (address, pin, phone, hours, payment instruction) is optional: a
    client that only knows the Phase-24 fields keeps working, and a profile field omitted on
    an edit is cleared — the same full-replacement rule the required fields already follow.
    """

    name: str = Field(min_length=1, max_length=SHOP_NAME_MAX, examples=["Nashik Farm Tools"])
    district: str = Field(min_length=1, max_length=96, examples=["Nashik"])
    description: str | None = Field(default=None, max_length=DESCRIPTION_MAX)
    address: str | None = Field(default=None, max_length=SHOP_ADDRESS_MAX)
    latitude: Decimal | None = Field(default=None, ge=-90, le=90, examples=["19.9975"])
    longitude: Decimal | None = Field(default=None, ge=-180, le=180, examples=["73.7898"])
    contact_phone: str | None = Field(default=None, max_length=SHOP_CONTACT_PHONE_MAX)
    opening_hours: dict[str, dict[str, object]] | None = Field(
        default=None,
        description=(
            "Day map: {\"mon\": {\"closed\": true}} or "
            "{\"mon\": {\"open\": \"09:00\", \"close\": \"18:00\"}}. Missing day = not listed."
        ),
    )
    opening_hours_note: str | None = Field(default=None, max_length=OPENING_HOURS_NOTE_MAX)
    payment_mode: PaymentMode | None = Field(
        default=None, description="cash, upi, bank_transfer or pay_later (published, not processed)"
    )
    payment_reference: str | None = Field(
        default=None, max_length=120, description="UPI id / account note shown to the farmer"
    )

    @field_validator("name")
    @classmethod
    def tidy_name(cls, value: str) -> str:
        name = _single_line(value)
        if not name:
            raise ValueError("name cannot be blank")
        return name

    @field_validator("district")
    @classmethod
    def valid_district(cls, value: str) -> str:
        return _district(value)

    @field_validator("description", "address", "opening_hours_note", "payment_reference")
    @classmethod
    def tidy_description(cls, value: str | None) -> str | None:
        return _single_line(value) if value else None

    @field_validator("contact_phone")
    @classmethod
    def tidy_phone(cls, value: str | None) -> str | None:
        if not value:
            return None
        phone = "".join(ch for ch in value if ch.isdigit() or ch == "+")
        if len(phone.lstrip("+")) < 6:
            raise ValueError("contact_phone is not a phone number")
        return phone

    @field_validator("opening_hours")
    @classmethod
    def valid_opening_hours(
        cls, value: dict[str, dict[str, object]] | None
    ) -> dict[str, dict[str, object]] | None:
        return _validate_opening_hours(value)

    @model_validator(mode="after")
    def pin_is_complete(self) -> "ShopWrite":
        # A half pin cannot be stored (the database CHECK agrees); refuse it early and clearly.
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("latitude and longitude must be given together")
        return self


class ShopRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    owner_id: int
    name: str
    district: str
    description: str | None
    # Storefront profile.
    address: str | None = None
    latitude: Decimal | None = None
    longitude: Decimal | None = None
    contact_phone: str | None = None
    opening_hours: dict[str, dict[str, object]] | None = None
    opening_hours_note: str | None = None
    verification_status: str = "unverified"
    payment_mode: str | None = None
    payment_reference: str | None = None
    created_at: datetime
    updated_at: datetime
    # Convenience for the owner screen; not a column.
    product_count: int = 0


class ShopWithProducts(ShopRead):
    products: list["ProductRead"] = Field(default_factory=list)


# --- products -----------------------------------------------------------------


class ProductWrite(BaseModel):
    """Create or edit a product.

    ``stock_units`` is the **untracked pool** only. It does not include units held in batches:
    an edit that sends the same pool value it read back never disturbs a batch receipt.
    """

    name: str = Field(min_length=1, max_length=PRODUCT_NAME_MAX, examples=["Steel hoe"])
    price_per_unit: Decimal = Field(
        gt=0, examples=["450.00"], description="INR per selling unit"
    )
    unit_label: str = Field(
        min_length=1, max_length=UNIT_LABEL_MAX, examples=["piece"],
        description="What one unit is: piece, bag, set…",
    )
    stock_units: int = Field(ge=0, examples=[12], description="Whole selling units in stock")
    low_stock_threshold: int | None = Field(
        default=None,
        ge=0,
        le=MAX_LOW_STOCK_THRESHOLD,
        examples=[5],
        description=(
            "Optional whole-unit alert level: the product is low in stock when available "
            "units are at or below this. Omit or null to disable, 0 to alert only at zero."
        ),
    )
    category: ProductCategory = ProductCategory.FARM_TOOL
    description: str | None = Field(default=None, max_length=DESCRIPTION_MAX)

    @field_validator("name", "unit_label")
    @classmethod
    def tidy_text(cls, value: str) -> str:
        text = _single_line(value)
        if not text:
            raise ValueError("cannot be blank")
        return text

    @field_validator("description")
    @classmethod
    def tidy_description(cls, value: str | None) -> str | None:
        return _single_line(value) if value else None

    @field_validator("stock_units", mode="before")
    @classmethod
    def whole_units(cls, value: object) -> object:
        # A float that is not a whole number is a mistake, not something to truncate.
        if isinstance(value, float) and not value.is_integer():
            raise ValueError("stock is counted in whole selling units")
        if isinstance(value, str) and value.strip() and "." in value:
            whole, _, frac = value.strip().partition(".")
            if frac.strip("0"):
                raise ValueError("stock is counted in whole selling units")
            return int(whole or 0)
        return value

    @field_validator("low_stock_threshold", mode="before")
    @classmethod
    def whole_threshold(cls, value: object) -> object:
        # Like stock, the threshold is a whole count of selling units.
        if isinstance(value, float) and not value.is_integer():
            raise ValueError("low_stock_threshold is counted in whole selling units")
        if isinstance(value, str) and value.strip() and "." in value:
            whole, _, frac = value.strip().partition(".")
            if frac.strip("0"):
                raise ValueError("low_stock_threshold is counted in whole selling units")
            return int(whole or 0)
        return value


class ProductStatusWrite(BaseModel):
    status: ProductStatus


class ProductRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    shop_id: int
    district: str
    category: str
    name: str
    price_per_unit: Money
    unit_label: str
    stock_units: int
    low_stock_threshold: int | None
    status: str
    description: str | None
    created_at: datetime
    updated_at: datetime
    # Derived, so every client agrees on what "no stock" means.
    in_stock: bool = True
    # Derived: published & a threshold is set & available units are at or below it.
    low_stock: bool = False
    # Shop name, filled in by the catalog query for display.
    shop_name: str | None = None
    # Comparable base-unit price (INR per kg / l / piece) when the pack label can be
    # normalised; both null otherwise. Lets a shopper compare a 5 kg bag with a 1 kg bag.
    unit_price_base_unit: str | None = None
    unit_price_amount: Decimal | None = None
    # --- batches (Retailer Workspace) ------------------------------------------
    # ``stock_units`` above is the untracked pool. These break the *sellable* quantity down:
    # sellable_units = stock_units + batch_units and is the number ordering and low-stock
    # alerts use. Expired units are physical stock that can no longer be sold.
    batch_count: int = 0
    batch_units: int = 0
    expired_units: int = 0
    sellable_units: int = 0
    next_expiry_date: date | None = None


class ProductDetail(ProductRead):
    """One product with its batches, for the owner's product screen."""

    batches: list["BatchRead"] = Field(default_factory=list)


class ProductPage(BaseModel):
    items: list[ProductRead]
    total: int
    limit: int
    offset: int


class ShopPage(BaseModel):
    items: list[ShopRead]
    total: int
    limit: int
    offset: int


# --- batches -------------------------------------------------------------------


class BatchWrite(BaseModel):
    """Receive a batch of a product.

    ``units`` are added to the product's sellable stock *through this batch*; the product's
    own ``stock_units`` pool is untouched, so an old client closing the product form with a
    stale ``stock_units`` value cannot wipe out a batch receipt. ``units`` itself is the
    received quantity (``received_units``), corrected downwards only by orders.
    """

    batch_number: str = Field(min_length=1, max_length=BATCH_NUMBER_MAX, examples=["LOT-2026-01"])
    units: int = Field(gt=0, le=MAX_BATCH_UNITS, examples=[20])
    manufactured_on: date | None = None
    expiry_date: date | None = None
    cost_per_unit: Decimal | None = Field(default=None, gt=0, examples=["380.00"])
    note: str | None = Field(default=None, max_length=300)

    @field_validator("batch_number")
    @classmethod
    def tidy_number(cls, value: str) -> str:
        text = _single_line(value)
        if not text:
            raise ValueError("batch_number cannot be blank")
        return text

    @field_validator("note")
    @classmethod
    def tidy_note(cls, value: str | None) -> str | None:
        return _single_line(value) if value else None

    @model_validator(mode="after")
    def dates_in_order(self) -> "BatchWrite":
        if (
            self.expiry_date is not None
            and self.manufactured_on is not None
            and self.expiry_date < self.manufactured_on
        ):
            raise ValueError("expiry_date cannot be before manufactured_on")
        return self


class BatchRead(BaseModel):
    id: int
    product_id: int
    batch_number: str
    manufactured_on: date | None = None
    expiry_date: date | None = None
    received_on: date
    received_units: int
    units: int
    cost_per_unit: Decimal | None = None
    note: str | None = None
    # Derived against today's date: an expired batch keeps its units but sells nothing.
    expired: bool = False
    sellable: int = 0
    created_at: datetime
    updated_at: datetime


class BatchPage(BaseModel):
    items: list[BatchRead]
    total: int
    limit: int
    offset: int


# --- product expiry view (dashboard) ------------------------------------------------


class ExpiringBatch(BaseModel):
    batch_id: int
    product_id: int
    product_name: str
    unit_label: str
    batch_number: str
    expiry_date: date
    units: int
    expired: bool
    days_left: int


class ExpiryOverview(BaseModel):
    today: date
    window_days: int
    expired_units: int
    expiring: list[ExpiringBatch]


__all__ = [
    "MAX_LOW_STOCK_THRESHOLD",
    "PRODUCT_CATEGORIES",
    "PRODUCT_STATUSES",
    "ProductPage",
    "ProductRead",
    "ProductStatusWrite",
    "ProductWrite",
    "ShopPage",
    "ShopRead",
    "ShopWithProducts",
    "ShopWrite",
]


# --- shop orders (Phase 25) ----------------------------------------------------

from app.core.shop_order import MAX_ORDER_UNITS, ShopOrderStatus  # noqa: E402
from app.core.storefront import (  # noqa: E402
    FULFILMENT_METHODS,
    ORDER_STATUSES,
    OrderAction,
)


def _parse_whole(value: object, what: str) -> object:
    """Reject a fractional count early instead of truncating it."""
    if isinstance(value, float) and not value.is_integer():
        raise ValueError(f"{what} is counted in whole selling units")
    if isinstance(value, str) and value.strip() and "." in value:
        whole, _, frac = value.strip().partition(".")
        if frac.strip("0"):
            raise ValueError(f"{what} is counted in whole selling units")
        return int(whole or 0)
    return value


class ShopOrderCreate(BaseModel):
    """A farmer requests whole selling units of a published product.

    The **total is not accepted from the client** — it is ``quantity × the product's price``,
    computed on the server, so a stale or edited price can never become the amount charged.
    ``fulfilment`` defaults to ``pickup``; ``delivery_requested: true`` is accepted as the
    older spelling of ``delivery`` and means the same thing.
    """

    quantity_units: int = Field(
        gt=0, le=MAX_ORDER_UNITS, examples=[2], description="Whole selling units"
    )
    note: str | None = Field(default=None, max_length=DESCRIPTION_MAX)
    # Explicit method, preferred over the boolean below.
    fulfilment: Literal["pickup", "delivery"] | None = Field(
        default=None, description="pickup (default) or delivery"
    )
    # Phase-25 spelling of "delivery_requested". Kept so existing clients keep meaning pickup
    # by omission and delivery by ``true``.
    delivery_requested: bool | None = Field(
        default=None,
        description="Ask the shop to deliver; omit or false for shop pickup (the default)",
    )
    # Same retry mechanism as a crop order: an identical key returns the original order.
    idempotency_key: str | None = Field(
        default=None, max_length=64, description="Optional; a retried request reuses the order"
    )

    @field_validator("quantity_units", mode="before")
    @classmethod
    def whole_units(cls, value: object) -> object:
        return _parse_whole(value, "quantity")

    @field_validator("note")
    @classmethod
    def tidy_note(cls, value: str | None) -> str | None:
        return _single_line(value) if value else None

    @field_validator("idempotency_key")
    @classmethod
    def tidy_key(cls, value: str | None) -> str | None:
        if not value:
            return None
        return value.strip() or None

    @model_validator(mode="after")
    def one_method(self) -> "ShopOrderCreate":
        # Both spellings, if sent, must agree — never silently prefer one.
        if self.fulfilment is not None and self.delivery_requested is not None:
            wanted = "delivery" if self.delivery_requested else "pickup"
            if wanted != self.fulfilment:
                raise ValueError("fulfilment and delivery_requested disagree")
        return self

    @property
    def method(self) -> str:
        if self.fulfilment is not None:
            return self.fulfilment
        return "delivery" if self.delivery_requested else "pickup"


class PriceRevisionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    revision: int
    # What was agreed before this revision.
    quantity_units: int
    price_per_unit: Money
    total_amount: Money
    reason: str | None
    created_at: datetime


class ShopOrderRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    product_id: int
    shop_id: int
    retailer_id: int
    farmer_id: int
    # Snapshotted at request time.
    product_name: str
    unit_label: str
    price_per_unit: Money
    quantity_units: int
    total_amount: Money
    district: str
    note: str | None
    status: ShopOrderStatus
    confirmed_at: datetime | None
    declined_at: datetime | None
    cancelled_at: datetime | None
    cancelled_by: str | None
    collected_at: datetime | None
    delivery_status: str = "not_required"
    delivered_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
    # --- Retailer Workspace ----------------------------------------------------
    # pickup | delivery, fixed when the order is placed.
    fulfilment: str = "pickup"
    declined_reason: str | None = None
    payment_instruction: str | None = None
    # > 0 once the owner corrected the agreement; each past agreement is in ``history``.
    price_revision: int = 0
    inventory_released_at: datetime | None = None
    # What may happen next, derived from (fulfilment, status) — the client renders buttons
    # from this instead of re-implementing the state machine.
    allowed_actions: list[OrderAction] = Field(default_factory=list)
    fully_delivered: bool = False
    # Display names, filled in for each party's list.
    shop_name: str | None = None
    farmer_name: str | None = None
    # Agreement history, oldest first — only on the single-order read.
    history: list[PriceRevisionRead] = Field(default_factory=list)


class ShopOrderPage(BaseModel):
    items: list[ShopOrderRead]
    total: int
    limit: int
    offset: int


# --- owner write payloads --------------------------------------------------------


class PriceRevisionCreate(BaseModel):
    """Correct the agreement on one *open* order (quantity, unit price, or both).

    The stored past agreement is written to history first; ``total_amount`` is always
    recomputed as quantity × price on the server. Confirmed orders cannot be revised —
    cancel and re-order instead — and no other order or the product's price is touched.
    """

    quantity_units: int | None = Field(default=None, gt=0, le=MAX_ORDER_UNITS)
    price_per_unit: Decimal | None = Field(default=None, gt=0, examples=["460.00"])
    reason: str | None = Field(default=None, max_length=300)

    @field_validator("quantity_units", mode="before")
    @classmethod
    def whole_units(cls, value: object) -> object:
        return _parse_whole(value, "quantity")

    @field_validator("price_per_unit")
    @classmethod
    def money_shape(cls, value: Decimal | None) -> Decimal | None:
        if value is None:
            return None
        if value.as_tuple().exponent < -2:  # type: ignore[operator]
            raise ValueError("price_per_unit supports at most 2 decimal places")
        return value

    @field_validator("reason")
    @classmethod
    def tidy_reason(cls, value: str | None) -> str | None:
        return _single_line(value) if value else None

    @model_validator(mode="after")
    def something_changes(self) -> "PriceRevisionCreate":
        if self.quantity_units is None and self.price_per_unit is None:
            raise ValueError("give quantity_units, price_per_unit, or both")
        return self


class DeclineCreate(BaseModel):
    """Decline a request, optionally telling the farmer why."""

    reason: str | None = Field(default=None, max_length=300, examples=["Only 2 left in stock"])

    @field_validator("reason")
    @classmethod
    def tidy_reason(cls, value: str | None) -> str | None:
        return _single_line(value) if value else None


class PaymentRecordCreate(BaseModel):
    """Record money the shop received for an order. Not a settlement."""

    amount: Decimal = Field(gt=0, examples=["900.00"])
    method: PaymentMode = PaymentMode.CASH
    reference: str | None = Field(default=None, max_length=120)
    received_at: datetime | None = Field(
        default=None, description="When it arrived; defaults to now"
    )
    note: str | None = Field(default=None, max_length=300)

    @field_validator("reference", "note")
    @classmethod
    def tidy_text(cls, value: str | None) -> str | None:
        return _single_line(value) if value else None


__all__ += [
    "BatchPage",
    "BatchRead",
    "BatchWrite",
    "DeclineCreate",
    "ExpiringBatch",
    "ExpiryOverview",
    "FULFILMENT_METHODS",
    "MAX_ORDER_UNITS",
    "ORDER_STATUSES",
    "PAYMENT_MODES",
    "PaymentRecordCreate",
    "PriceRevisionCreate",
    "PriceRevisionRead",
    "ProductDetail",
    "ShopOrderCreate",
    "ShopOrderPage",
    "ShopOrderRead",
]
