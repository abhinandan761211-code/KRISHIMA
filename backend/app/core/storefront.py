"""Retailer storefront rules: shop profile, fulfilment, order lifecycle, payments, batches.

Everything here is a *decision written once*: the enums the API and the database both
validate, the one table of allowed order transitions per fulfilment method, the set of
statuses that count as a sale, and the rule for which stock is sellable. Services import
these instead of re-deriving them, so a report total and a stock count can never disagree.

Why a separate module instead of extending :mod:`app.core.shop` /:mod:`app.core.shop_order`?
Those two are Phase 24/25 and are imported by working, tested code. This module is strictly
additive — it re-exports the old names where they are still the answer, so callers can move
gradually and the old import paths keep working.

Key decisions
-------------
**Sellable stock.** ``shop_products.stock_units`` stays the *untracked/unbatched* pool and is
what the catalog already shows. Batches (``shop_product_batches``) add *tracked* units on top.
Sellable quantity = the pool **plus** every batch that is not expired and has units left.
The owner's ``stock_units`` edits only ever touch the pool, so a restock through a batch can
never be silently overwritten by an old client that still sends ``stock_units``.

**Expiry.** A batch is expired once ``expiry_date < today`` (in the shop's clock —
currently the server's UTC date; see the decisions note for the timezone question). Expired
batches are never allocated, are excluded from sellable stock and from low-stock alerts, and
their units are reported separately as ``expired_units`` so the owner can act.

**Allocation.** Confirmation takes units from batches first-in-first-out by expiry (earliest
expiry first, undated batches last), then from the pool. Every unit taken is written to
``shop_order_allocations`` against the order, so cancellation restores exactly what was taken
— a cancelled order gives the same batch its units back.
"""

from __future__ import annotations

from datetime import date
from enum import StrEnum

from app.core.activity import india_today


# --- shop profile ---------------------------------------------------------------


class ShopVerificationState(StrEnum):
    """Where the shop is in onboarding. Phase 1 only ever produces ``unverified``.

    The other states exist so the column, the API and the type generation do not change when
    the verification workflow (documents, reviewer, decision) is built. Nothing in Phase 1
    transitions a shop out of ``unverified`` — there is no reviewer yet.
    """

    UNVERIFIED = "unverified"
    PENDING = "pending"
    VERIFIED = "verified"
    REJECTED = "rejected"


SHOP_VERIFICATION_STATES: tuple[str, ...] = tuple(s.value for s in ShopVerificationState)

SHOP_ADDRESS_MAX = 400
SHOP_CONTACT_PHONE_MAX = 20
OPENING_HOURS_NOTE_MAX = 400

# 0 = Monday … 6 = Sunday, matching ``datetime.date.weekday()``.
DAYS: tuple[str, ...] = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")

# A day's hours are either closed or an ``open``/``close`` pair of ``HH:MM`` strings. Kept as
# a dict ``{day: {"closed": True} | {"open": "09:00", "close": "18:00"}}`` so a partial week
# (or none at all) is valid — every real shop is closed some day.
OpeningHoursDay = dict[str, object]
OpeningHoursMap = dict[str, OpeningHoursDay]


class FulfilmentMethod(StrEnum):
    """How an order reaches the farmer.

    ``pickup`` is what every existing shop order is: confirmed, then collected at the shop.
    ``delivery`` mirrors the pre-existing ``delivery_status`` axis (``pending`` ->
    ``delivered``) but makes it the order's chosen method, and a delivered order is completed
    by that act instead of by collection.
    """

    PICKUP = "pickup"
    DELIVERY = "delivery"


FULFILMENT_METHODS: tuple[str, ...] = tuple(m.value for m in FulfilmentMethod)


# --- order lifecycle ------------------------------------------------------------

# Statuses are the Phase-25 set, with ``declined_reason`` added. No status is renamed or
# removed, so every existing row stays valid and every existing client keeps working.
ORDER_STATUSES: tuple[str, ...] = (
    "requested",
    "confirmed",
    "declined",
    "cancelled",
    "collected",
)


class OrderAction(StrEnum):
    """The verbs that move an order. Each is one API endpoint."""

    CONFIRM = "confirm"
    DECLINE = "decline"
    COLLECT = "collect"
    DELIVER = "deliver"
    CANCEL = "cancel"


# The single source of truth for "what may happen next". ``(method, status) -> allowed actions``.
# A method with no entry for a status means nothing further may happen to it.
TRANSITIONS: dict[tuple[FulfilmentMethod, str], frozenset[OrderAction]] = {
    # Pickup: request -> confirmed -> collected.
    (FulfilmentMethod.PICKUP, "requested"): frozenset({OrderAction.CONFIRM, OrderAction.DECLINE, OrderAction.CANCEL}),
    (FulfilmentMethod.PICKUP, "confirmed"): frozenset({OrderAction.COLLECT, OrderAction.CANCEL}),
    # Delivery: request -> confirmed -> delivered.
    (FulfilmentMethod.DELIVERY, "requested"): frozenset({OrderAction.CONFIRM, OrderAction.DECLINE, OrderAction.CANCEL}),
    (FulfilmentMethod.DELIVERY, "confirmed"): frozenset({OrderAction.DELIVER, OrderAction.CANCEL}),
}

# Statuses after which nothing may change.
TERMINAL_STATUSES: frozenset[str] = frozenset({"declined", "cancelled", "collected"})


def actions_for(method: str, status: str) -> frozenset[OrderAction]:
    """The actions allowed right now. An unknown method/status allows nothing."""
    try:
        fulfilment = FulfilmentMethod(method)
    except ValueError:
        return frozenset()
    return TRANSITIONS.get((fulfilment, status), frozenset())


def is_allowed(method: str, status: str, action: OrderAction) -> bool:
    return action in actions_for(method, status)


# --- what counts as a sale -------------------------------------------------------

# Sales that exist: confirmed (stock committed, money owed), collected (picked up) and
# delivered (reached the farmer). Requests have not been accepted and are NOT sales;
# declined/cancelled never were.
SALE_STATUSES: frozenset[str] = frozenset({"confirmed", "collected"})
DELIVERY_SALE_STATUSES: frozenset[str] = frozenset({"confirmed"})


def is_sale(method: str, status: str) -> bool:
    """Whether this order is a sale for reporting purposes.

    * pickup: ``confirmed`` (agreed, stock committed) and ``collected`` (fulfilled);
    * delivery: ``confirmed`` — a delivery order stays ``confirmed`` when it is delivered,
      so this one status covers both "agreed" and "fulfilled".

    ``requested`` is deliberately excluded: an unaccepted request is not revenue.
    """
    if method == FulfilmentMethod.DELIVERY.value:
        return status in DELIVERY_SALE_STATUSES
    return status in SALE_STATUSES


# Actionable work on the owner's dashboard: orders waiting on the shop.
ACTIONABLE_STATUSES: dict[str, tuple[str, ...]] = {
    FulfilmentMethod.PICKUP.value: ("requested",),
    FulfilmentMethod.DELIVERY.value: ("requested",),
}


# --- payments (recorded, not processed) ------------------------------------------


class PaymentMode(StrEnum):
    """How the shop expects to be paid. Informational for now — the platform moves no money.

    ``upi`` and ``bank_transfer`` carry a reference the farmer is shown; ``cash`` and
    ``pay_later`` carry none. A full payment/settlement ledger is a later phase; this only
    records what the shop published so both sides see the same instruction.
    """

    CASH = "cash"
    UPI = "upi"
    BANK_TRANSFER = "bank_transfer"
    PAY_LATER = "pay_later"


PAYMENT_MODES: tuple[str, ...] = tuple(m.value for m in PaymentMode)


# --- batches ---------------------------------------------------------------------

BATCH_NUMBER_MAX = 60
BATCH_REFERENCE_MAX = 60
MAX_BATCH_UNITS = 1_000_000


def is_expired(expiry_date: date | None, today: date) -> bool:
    """A batch is expired on the day *after* its expiry date — stock expires at end of day."""
    return expiry_date is not None and expiry_date < today


def today() -> date:
    """The shop's working date, in **India's** calendar.

    Same helper the Crop Calendar and attendance use (:func:`app.core.activity.india_today`),
    so a batch that expires "today" expires on the same date whichever module is asked. A
    server running in UTC would otherwise be a day behind between 18:30 and 24:00 UTC.
    One definition used by sellable stock, expiry and low-stock alike means a product cannot
    be "sellable" in one screen and "expired" in another. A *per-shop* timezone is an open
    decision for a later phase.
    """
    return india_today()





__all__ = [
    "ACTIONABLE_STATUSES",
    "BATCH_NUMBER_MAX",
    "BATCH_REFERENCE_MAX",
    "DAYS",
    "DELIVERY_SALE_STATUSES",
    "FULFILMENT_METHODS",

    "FulfilmentMethod",
    "MAX_BATCH_UNITS",
    "OPENING_HOURS_NOTE_MAX",
    "OrderAction",
    "ORDER_STATUSES",
    "PAYMENT_MODES",
    "PaymentMode",
    "SALE_STATUSES",
    "SHOP_ADDRESS_MAX",
    "SHOP_CONTACT_PHONE_MAX",
    "SHOP_VERIFICATION_STATES",
    "ShopVerificationState",
    "TERMINAL_STATUSES",
    "TRANSITIONS",
    "actions_for",
    "is_allowed",
    "is_expired",
    "is_sale",
    "today",
]
