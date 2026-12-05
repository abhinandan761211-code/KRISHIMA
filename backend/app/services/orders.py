"""Order lifecycle: request, confirm (stock reservation), cancel.

Concurrency strategy
--------------------
* **Confirmation** takes ``SELECT ... FOR UPDATE`` on the listing row, then performs
  one atomic ``UPDATE ... WHERE available_kg >= :qty``. The row lock serialises
  competing confirmations *and* listing edits (which also update that row), while the
  conditional update makes the stock check and the deduction a single statement.
* **Cancellation** and **pickup** both lock the order row first, so they cannot
  interleave: whoever gets the lock first wins, and the other sees the new state.
  Stock is released only when the order actually moves from ``confirmed`` to
  ``cancelled``, so it is released exactly once.

Closed listings (Phase 15)
--------------------------
Closing a linked listing released its unsold, unreserved stock back to the harvest lot
and left only the confirmed/delivered quantity allocated. Cancelling such an order must
return its quantity **to the lot** rather than resurrect `available_kg` on a listing that
can no longer sell. The same order row lock is already held, and the lot is released with
the same conditional ``UPDATE`` (guarded so it can never run twice).
"""

from datetime import UTC, datetime
from decimal import Decimal

from fastapi import HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.order_status import CancelledBy, OrderStatus, ShipmentStatus
from app.models.crop_listing import CropListing
from app.models.order import Order, OrderStatusHistory, Shipment
from app.models.user import User
from app.services import harvest as harvest_service
from app.services.notifications import (
    notify_order_cancelled,
    notify_order_confirmed,
)


def money(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"))


def record_order_status(
    db: Session,
    order: Order,
    *,
    from_status: str | None,
    to_status: str,
    actor: User,
    actor_role: str,
) -> None:
    db.add(
        OrderStatusHistory(
            order_id=order.id,
            from_status=from_status,
            to_status=to_status,
            actor_id=actor.id,
            actor_role=actor_role,
        )
    )


def lock_order(db: Session, order_id: int) -> Order:
    """Lock and return an order row for a state transition.

    ``SELECT ... FOR UPDATE`` blocks a concurrent cancel/pickup until this
    transaction finishes, which is what makes those races safe.

    A waiter re-checks the state *after* it acquires the lock, so the caller must
    hold a session made with ``expire_on_commit=False`` (as ``get_db`` does): the
    statement returns the freshly committed row, not a cached object.
    """
    order = db.scalars(select(Order).where(Order.id == order_id).with_for_update()).first()
    if order is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Order not found")
    return order


def confirm_order(db: Session, order: Order, farmer: User) -> Order:
    """Confirm a requested order, reserving stock exactly once.

    Must be called inside a transaction; the caller commits.
    """
    if order.status == OrderStatus.CONFIRMED:
        # Idempotent: a repeat confirmation returns the same order without
        # deducting stock a second time.
        return order
    if order.status == OrderStatus.CANCELLED:
        raise HTTPException(
            status.HTTP_409_CONFLICT, detail="Order was cancelled and cannot be confirmed"
        )
    if order.status == OrderStatus.COMPLETED:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="Order is already completed")
    if order.status != OrderStatus.REQUESTED:
        raise HTTPException(
            status.HTTP_409_CONFLICT, detail=f"Order cannot be confirmed from '{order.status}'"
        )

    # Serialise against other confirmations and against listing edits.
    listing = db.scalars(
        select(CropListing).where(CropListing.id == order.listing_id).with_for_update()
    ).first()
    if listing is None:  # pragma: no cover - FK guarantees it exists
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Listing not found")
    if listing.status != "active":
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail="Listing is closed; new confirmations are not allowed",
        )

    # Atomic check-and-deduct. The row is already locked, so this cannot race.
    result = db.execute(
        update(CropListing)
        .where(
            CropListing.id == listing.id,
            CropListing.available_kg >= order.quantity_kg,
        )
        .values(available_kg=CropListing.available_kg - order.quantity_kg)
        .returning(CropListing.available_kg)
    ).first()
    if result is None:
        # Raise without rollback: the router rolls back the whole request on error,
        # so no partial state can be committed.
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail=(
                f"Insufficient stock: {listing.available_kg} kg available, "
                f"{order.quantity_kg} kg requested"
            ),
        )

    order.status = OrderStatus.CONFIRMED.value
    order.confirmed_at = datetime.now(UTC)
    record_order_status(
        db,
        order,
        from_status=OrderStatus.REQUESTED.value,
        to_status=OrderStatus.CONFIRMED.value,
        actor=farmer,
        actor_role="farmer",
    )
    # Only reached on a real transition, so a repeated confirm cannot notify twice.
    notify_order_confirmed(db, order)
    db.flush()
    return order


def cancel_order(db: Session, order: Order, actor: User, cancelled_by: CancelledBy) -> Order:
    """Cancel an order before pickup, releasing stock exactly once.

    Must be called inside a transaction; the caller commits.
    """
    if order.status == OrderStatus.CANCELLED:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="Order is already cancelled")
    if order.status == OrderStatus.COMPLETED:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="Order is already completed")

    shipment = db.scalars(
        select(Shipment).where(Shipment.order_id == order.id).with_for_update()
    ).first()

    # The order lock is held, but the *order* row may have changed while this
    # transaction waited for it (a cancel or a delivery that committed first).
    # Re-read its status with a populated refresh, otherwise this session keeps
    # seeing the stale identity-map copy and would overwrite that committed state.
    db.refresh(order)
    if order.status == OrderStatus.CANCELLED:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="Order is already cancelled")
    if order.status == OrderStatus.COMPLETED:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="Order is already completed")

    # Cancellation is only allowed before the goods leave the farmer.
    if shipment is not None and shipment.status in {
        ShipmentStatus.PICKED_UP.value,
        ShipmentStatus.IN_TRANSIT.value,
        ShipmentStatus.DELIVERED.value,
    }:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail=(
                f"Cannot cancel after pickup (shipment is '{shipment.status}'); "
                "the order is already in transit"
            ),
        )

    previous = order.status
    released_kg: Decimal | None = None
    if order.status == OrderStatus.CONFIRMED:
        # Lock the listing before deciding where the stock goes, so the decision cannot
        # race a close/edit that changes `status`/`quantity_kg` under us.
        listing = db.scalars(
            select(CropListing).where(CropListing.id == order.listing_id).with_for_update()
        ).first()

        if listing is not None and listing.status != "active" and listing.harvest_lot_id is not None:
            # A closed linked listing cannot sell this stock any more: closing already
            # released all its unsold, unreserved stock to the lot and kept only this
            # order's quantity allocated. Return that quantity to the lot instead of
            # resurrecting `available_kg` on a listing nobody can buy from.
            harvest_service.lock_lot(db, listing.harvest_lot_id)
            harvest_service.release(db, listing.harvest_lot_id, order.quantity_kg)
            # The listing no longer reserves this quantity from its lot.
            listing.allocated_kg = max(
                Decimal("0"), Decimal(listing.allocated_kg) - Decimal(order.quantity_kg)
            )
            released_kg = order.quantity_kg
        else:
            # Release the reserved stock. The conditional update guarantees this can
            # only succeed once, even if two cancellations race.
            updated = db.execute(
                update(CropListing)
                .where(
                    CropListing.id == order.listing_id,
                    CropListing.available_kg + order.quantity_kg <= CropListing.quantity_kg,
                )
                .values(available_kg=CropListing.available_kg + order.quantity_kg)
                .returning(CropListing.available_kg)
            ).first()
            if updated is None:  # pragma: no cover - invariant violation
                raise HTTPException(
                    status.HTTP_409_CONFLICT,
                    detail="Could not release stock: listing quantity no longer covers this order",
                )
            released_kg = order.quantity_kg

    if shipment is not None and shipment.status == ShipmentStatus.ASSIGNED.value:
        shipment.status = ShipmentStatus.CANCELLED.value
        shipment.cancelled_at = datetime.now(UTC)

    order.status = OrderStatus.CANCELLED.value
    order.cancelled_at = datetime.now(UTC)
    order.cancelled_by = cancelled_by.value
    record_order_status(
        db,
        order,
        from_status=previous,
        to_status=OrderStatus.CANCELLED.value,
        actor=actor,
        actor_role=cancelled_by.value,
    )
    if released_kg is not None:
        db.flush()
    notify_order_cancelled(db, order, actor_role=cancelled_by.value, shipment=shipment)
    return order
