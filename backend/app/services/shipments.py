"""Shipment lifecycle: assignment and status transitions.

Transitions are strictly forward and each one is recorded with its actor and
timestamp. Delivery completes the order; it never restores stock (delivered stock
stays deducted).
"""

from datetime import UTC, datetime
from dataclasses import dataclass

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.order_status import (
    SHIPMENT_TRANSITIONS,
    OrderStatus,
    ShipmentStatus,
)
from app.models.order import Order, OrderStatusHistory, Shipment, ShipmentEvent
from app.models.user import User
from app.services.notifications import (
    notify_order_completed,
    notify_shipment_assigned,
    notify_shipment_status,
)

_TS_COLUMN = {
    ShipmentStatus.PICKED_UP: "picked_up_at",
    ShipmentStatus.IN_TRANSIT: "in_transit_at",
    ShipmentStatus.DELIVERED: "delivered_at",
}


@dataclass(frozen=True)
class DeliveryProofInput:
    """The optional evidence attached at the delivered transition (Phase 11)."""

    note: str | None = None
    storage_path: str | None = None
    mime_type: str | None = None
    size_bytes: int | None = None


def record_shipment_event(
    db: Session,
    shipment: Shipment,
    *,
    from_status: str | None,
    to_status: str,
    actor: User,
    actor_role: str,
) -> None:
    db.add(
        ShipmentEvent(
            shipment_id=shipment.id,
            from_status=from_status,
            to_status=to_status,
            actor_id=actor.id,
            actor_role=actor_role,
        )
    )


def assign_transporter(db: Session, order: Order, transporter: User, farmer: User) -> Shipment:
    """Assign a transporter to a confirmed order (one shipment per order)."""
    if order.status != OrderStatus.CONFIRMED:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail=f"Only confirmed orders can be assigned a transporter (order is '{order.status}')",
        )

    existing = db.scalars(select(Shipment).where(Shipment.order_id == order.id)).first()
    if existing is not None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail=f"Order already has a shipment (id={existing.id}, status='{existing.status}')",
        )

    shipment = Shipment(
        order_id=order.id,
        transporter_id=transporter.id,
        assigned_by=farmer.id,
        status=ShipmentStatus.ASSIGNED.value,
    )
    db.add(shipment)
    db.flush()
    record_shipment_event(
        db,
        shipment,
        from_status=None,
        to_status=ShipmentStatus.ASSIGNED.value,
        actor=farmer,
        actor_role="farmer",
    )
    notify_shipment_assigned(db, order, shipment)
    return shipment


def advance_shipment(
    db: Session,
    shipment: Shipment,
    target: ShipmentStatus,
    actor: User,
    *,
    proof: DeliveryProofInput | None = None,
) -> Shipment:
    """Move a shipment exactly one step forward.

    The caller must hold the shipment row lock (``SELECT ... FOR UPDATE``) so this
    cannot interleave with a concurrent cancellation.

    ``proof`` is only used for the ``delivered`` step: the transporter may attach an
    optional note and/or one photo. The actor and timestamp of the delivery itself live
    on the ``shipment_events`` row written below; the proof adds the evidence and never
    replaces the buyer's separate receipt confirmation.
    """
    # Same reasoning as ``cancel_order``: the row may have moved while this
    # transaction waited for the lock, so re-read before validating the step.
    db.refresh(shipment)
    current = ShipmentStatus(shipment.status)
    expected = SHIPMENT_TRANSITIONS.get(current)
    if expected is None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail=f"Shipment is '{current.value}' and cannot transition any further",
        )
    if target != expected:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail=(
                f"Invalid transition from '{current.value}' to '{target.value}'; "
                f"expected '{expected.value}'"
            ),
        )

    shipment.status = target.value
    setattr(shipment, _TS_COLUMN[target], datetime.now(UTC))
    record_shipment_event(
        db,
        shipment,
        from_status=current.value,
        to_status=target.value,
        actor=actor,
        actor_role="transporter",
    )

    if target == ShipmentStatus.DELIVERED:
        order = db.scalars(
            select(Order).where(Order.id == shipment.order_id).with_for_update()
        ).first()
        if order is not None and order.status == OrderStatus.CONFIRMED:
            order.status = OrderStatus.COMPLETED.value
            order.completed_at = datetime.now(UTC)
            db.add(
                OrderStatusHistory(
                    order_id=order.id,
                    from_status=OrderStatus.CONFIRMED.value,
                    to_status=OrderStatus.COMPLETED.value,
                    actor_id=actor.id,
                    actor_role="transporter",
                )
            )
            notify_order_completed(db, order, shipment)
            if proof is not None and order is not None:
                # Imported here to keep the module graph acyclic (delivery_ops imports
                # payments, which imports this package's models).
                from app.services.delivery_ops import record_delivery_proof

                record_delivery_proof(
                    db,
                    order,
                    shipment,
                    actor,
                    note=proof.note,
                    storage_path=proof.storage_path,
                    mime_type=proof.mime_type,
                    size_bytes=proof.size_bytes,
                )
    else:
        order = db.scalars(select(Order).where(Order.id == shipment.order_id)).first()
        if order is not None:
            notify_shipment_status(db, order, shipment, target.value)
    db.flush()
    return shipment
