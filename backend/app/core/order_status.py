"""Order and shipment status machines (Phase 3).

Order status and shipment status are independent. The only coupling is that a
``delivered`` shipment completes its order, and cancelling an order cancels its
pre-delivery shipment.
"""

from enum import StrEnum


class OrderStatus(StrEnum):
    REQUESTED = "requested"
    CONFIRMED = "confirmed"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class CancelledBy(StrEnum):
    BUYER = "buyer"
    FARMER = "farmer"


class ShipmentStatus(StrEnum):
    ASSIGNED = "assigned"
    PICKED_UP = "picked_up"
    IN_TRANSIT = "in_transit"
    DELIVERED = "delivered"
    CANCELLED = "cancelled"


# The single legal forward path for a shipment.
SHIPMENT_TRANSITIONS: dict[ShipmentStatus, ShipmentStatus] = {
    ShipmentStatus.ASSIGNED: ShipmentStatus.PICKED_UP,
    ShipmentStatus.PICKED_UP: ShipmentStatus.IN_TRANSIT,
    ShipmentStatus.IN_TRANSIT: ShipmentStatus.DELIVERED,
}

# Statuses after which a shipment can no longer move.
TERMINAL_SHIPMENT_STATUSES = frozenset({ShipmentStatus.DELIVERED, ShipmentStatus.CANCELLED})

# Orders in these states hold reserved stock.
STOCK_HOLDING_ORDER_STATUSES = frozenset({OrderStatus.CONFIRMED})
