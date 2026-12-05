"""Derived presentation fields for orders and shipments (Phase 7A).

The mobile pilot needs two facts on every order list: *whose* order this is from
the caller's point of view, and the *single next action* that role can take. Both
are computed from the stored state machine, so the UI can never offer a button
the API would refuse.

``next_action`` values (stable strings; the frontend localises the labels):

| Value | Who | Meaning |
| --- | --- | --- |
| ``confirm`` | farmer | order is ``requested`` |
| ``assign_transporter`` | farmer | order is ``confirmed`` and has no shipment |
| ``cancel`` | farmer / buyer | order is ``requested`` or ``confirmed``, goods not picked up |
| ``track_delivery`` | farmer / buyer | a shipment exists and is not delivered or cancelled |
| ``confirm_receipt`` | buyer | shipment is ``delivered`` and the buyer has not confirmed receipt |
| ``submit_payment`` | buyer | order confirmed/completed and the payment is still ``unpaid`` |
| ``await_payment`` | farmer | order confirmed/completed and the buyer has sent no payment |
| ``await_confirmation`` | buyer | order ``requested``, waiting on the farmer |
| ``await_transporter`` | buyer | order ``confirmed``, no shipment yet |
| ``await_pickup`` | transporter | shipment is ``assigned`` |
| ``await_delivery`` | transporter | shipment is ``picked_up`` or ``in_transit`` |
| ``none`` | any | nothing left to do (completed, cancelled, delivered) |
"""

from app.core.order_status import SHIPMENT_TRANSITIONS, OrderStatus, ShipmentStatus
from app.models.order import Order, Shipment


def viewer_role(user_id: int, order: Order) -> str | None:
    if order.farmer_id == user_id:
        return "farmer"
    if order.buyer_id == user_id:
        return "buyer"
    return None


def next_action_for(
    order: Order,
    shipment: Shipment | None,
    role: str | None,
    *,
    receipt_confirmed: bool = False,
    payment_status: str | None = None,
) -> str:
    status = order.status
    shipment_status = ShipmentStatus(shipment.status) if shipment is not None else None

    # Delivery completed the order, but the buyer still has one step: confirming they
    # actually received the goods. That is separate from the transporter's event.
    if (
        role == "buyer"
        and shipment_status == ShipmentStatus.DELIVERED
        and not receipt_confirmed
    ):
        return "confirm_receipt"

    # Assignment comes before anything else for a farmer whose order has no shipment:
    # a confirmed order cannot start delivery until a transporter exists.
    if role == "farmer" and status == OrderStatus.CONFIRMED.value and shipment is None:
        return "assign_transporter"
    if role == "buyer" and status == OrderStatus.CONFIRMED.value and shipment_status is None:
        return "await_transporter"

    if status != OrderStatus.CANCELLED.value and shipment_status not in (
        None,
        ShipmentStatus.DELIVERED,
        ShipmentStatus.CANCELLED,
    ):
        # A live delivery is the buyer's and farmer's one action while goods are moving;
        # the payment record (Phase 10) is visible in the order card and waits its turn.
        if role in ("buyer", "farmer"):
            return "track_delivery"

    if status in (OrderStatus.COMPLETED.value, OrderStatus.CANCELLED.value):
        # Delivery is done. The only things still outstanding are the buyer's own receipt
        # (handled above) and, for a completed order, the payment record (Phase 10).
        if status == OrderStatus.COMPLETED.value and shipment_status != ShipmentStatus.CANCELLED:
            if payment_status == "unpaid" and role == "buyer":
                return "submit_payment"
            if payment_status == "payment_sent" and role == "farmer":
                return "confirm_payment"
        return "none"
    if shipment_status in (ShipmentStatus.DELIVERED, ShipmentStatus.CANCELLED):
        return "none"

    if role == "farmer":
        if status == OrderStatus.REQUESTED.value:
            return "confirm"
        return "none"

    if role == "buyer":
        if status == OrderStatus.REQUESTED.value:
            return "await_confirmation"

    if role == "transporter" and shipment_status is not None:
        if shipment_status == ShipmentStatus.ASSIGNED:
            return "await_pickup"
        if shipment_status in (ShipmentStatus.PICKED_UP, ShipmentStatus.IN_TRANSIT):
            return "await_delivery"
    return "none"


def next_status_for(shipment: Shipment | None) -> ShipmentStatus | None:
    """The single legal next shipment step, or None when the shipment is terminal."""
    if shipment is None:
        return None
    return SHIPMENT_TRANSITIONS.get(ShipmentStatus(shipment.status))
