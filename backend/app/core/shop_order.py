"""Shop order rules (Phase 25).

A shop order is a farmer buying **whole selling units** of one catalog product for pickup.
The status machine is small and every transition is decided here, once:

* ``requested``  — the farmer asked; nothing is reserved yet;
* ``confirmed``  — the shop owner agreed and the units are **reserved**;
* ``declined``   — the shop owner said no; nothing was reserved;
* ``cancelled``  — either side backed out; a confirmed order releases its units;
* ``collected``  — the farmer picked it up; the shop is done with it.

Only a confirmed order holds stock. That keeps the catalog honest while a request is pending.
"""

from __future__ import annotations

from enum import StrEnum


class ShopOrderStatus(StrEnum):
    REQUESTED = "requested"
    CONFIRMED = "confirmed"
    DECLINED = "declined"
    CANCELLED = "cancelled"
    COLLECTED = "collected"


SHOP_ORDER_STATUSES: tuple[str, ...] = tuple(s.value for s in ShopOrderStatus)

# A confirmed order is the only state that holds reserved units.
STOCK_HOLDING_STATUSES: frozenset[str] = frozenset({ShopOrderStatus.CONFIRMED.value})

# Either party may cancel until the farmer collects.
CANCELLABLE_STATUSES: frozenset[str] = frozenset(
    {ShopOrderStatus.REQUESTED.value, ShopOrderStatus.CONFIRMED.value}
)


class CancelledBy(StrEnum):
    FARMER = "farmer"
    RETAILER = "retailer"


MAX_ORDER_UNITS = 100_000


def is_reserved(status: str) -> bool:
    return status in STOCK_HOLDING_STATUSES


# --- delivery (Farm Supplies) ------------------------------------------------
#
# Delivery is tracked separately from the order status, because "the shop confirmed the order"
# and "the supplies reached the farmer" are different facts.
#
# * ``not_required`` — the default: the farmer collects at the shop (existing behaviour);
# * ``pending``       — the farmer asked for delivery; the shop has not delivered yet;
# * ``delivered``     — the shop marked the supplies delivered, closing the loop.


class DeliveryStatus(StrEnum):
    NOT_REQUIRED = "not_required"
    PENDING = "pending"
    DELIVERED = "delivered"


DELIVERY_STATUSES: tuple[str, ...] = tuple(s.value for s in DeliveryStatus)
