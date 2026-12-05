"""Warehouse physical stock: receiving lots and dispatching from them.

Two ceilings, both checked **in the same transaction** that writes the movement:

* **Booking capacity** — a booking reserves ``quantity_kg``. Everything ever received
  under it (less nothing, since outward movements only free *physical* space) may not
  exceed that reservation.
* **Warehouse capacity** — ``capacity_kg`` of physical space. What is stored right now is
  every lot's remaining stock, wherever its booking is in time. Stock that outlives the
  booking it arrived under still occupies the warehouse, so an earlier booking that has
  ended keeps counting.

Locking mirrors the booking flow: ``SELECT ... FOR UPDATE`` on the warehouse row, so two
receipts for the same warehouse serialise and the second re-reads the first's committed
stock before deciding it fits.

Idempotency: a movement carries an optional ``idempotency_key``, unique per operator. A
retry returns the original movement unchanged, so a repeated submission never stores the
goods twice or consumes capacity twice.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.capacity import BookingStatus
from app.models.user import User
from app.models.warehouse import Warehouse, WarehouseBooking
from app.models.warehouse_stock import StockLot, StockMovement
from app.services.warehouses import lock_warehouse

ZERO = Decimal("0")


# --- arithmetic ---------------------------------------------------------------


def _kg(value: Decimal) -> str:
    text = format(Decimal(value).normalize(), "f")
    return f"{text} kg"


def dispatched_kg(db: Session, lot_id: int) -> Decimal:
    """Total outward from one lot."""
    total = db.scalar(
        select(func.coalesce(func.sum(StockMovement.quantity_kg), 0)).where(
            StockMovement.lot_id == lot_id, StockMovement.direction == "out"
        )
    )
    return Decimal(total or 0)


def lot_remaining_kg(db: Session, lot: StockLot) -> Decimal:
    return Decimal(lot.received_kg) - dispatched_kg(db, lot.id)


def booking_received_kg(db: Session, booking_id: int) -> Decimal:
    total = db.scalar(
        select(func.coalesce(func.sum(StockLot.received_kg), 0)).where(
            StockLot.booking_id == booking_id
        )
    )
    return Decimal(total or 0)


def warehouse_stored_kg(db: Session, warehouse_id: int) -> Decimal:
    """Everything physically on the floor: received minus dispatched, per lot.

    Not scoped to dates or booking status on purpose — goods that arrived under a
    booking which has since ended are still taking up space.
    """
    per_lot = (
        select(
            StockLot.id.label("lot_id"),
            StockLot.received_kg.label("received_kg"),
        )
        .where(StockLot.warehouse_id == warehouse_id)
        .subquery()
    )
    received = db.scalar(
        select(func.coalesce(func.sum(per_lot.c.received_kg), 0))
    )
    out = db.scalar(
        select(func.coalesce(func.sum(StockMovement.quantity_kg), 0)).where(
            StockMovement.warehouse_id == warehouse_id, StockMovement.direction == "out"
        )
    )
    return Decimal(received or 0) - Decimal(out or 0)


# --- visibility ---------------------------------------------------------------


def _conflict(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, detail=detail)


def _not_found(what: str) -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, detail=f"{what} not found")


def owned_booking(db: Session, booking_id: int, operator: User) -> tuple[WarehouseBooking, Warehouse]:
    """This operator's own booking, or 404 — never 403, so ids stay unconfirmed."""
    booking = db.get(WarehouseBooking, booking_id)
    if booking is None:
        raise _not_found("Booking")
    warehouse = db.get(Warehouse, booking.warehouse_id)
    if warehouse is None or warehouse.operator_id != operator.id:
        raise _not_found("Booking")
    return booking, warehouse


def visible_lot(db: Session, lot_id: int, user: User) -> tuple[StockLot, str]:
    """``(lot, 'operator' | 'customer')`` if the caller may see it, else 404."""
    lot = db.get(StockLot, lot_id)
    if lot is None:
        raise _not_found("Stock lot")
    if lot.requester_id == user.id:
        return lot, "customer"
    warehouse = db.get(Warehouse, lot.warehouse_id)
    if warehouse is not None and warehouse.operator_id == user.id:
        return lot, "operator"
    raise _not_found("Stock lot")


# --- idempotency --------------------------------------------------------------


def _movement_for_key(db: Session, actor_id: int, key: str | None) -> StockMovement | None:
    if key is None:
        return None
    return db.scalars(
        select(StockMovement).where(
            StockMovement.actor_id == actor_id, StockMovement.idempotency_key == key
        )
    ).first()


def _save_movement(
    db: Session, movement: StockMovement, actor_id: int, key: str | None
) -> StockMovement | None:
    """Flush one movement, returning the existing one on a lost idempotency race.

    A ``SAVEPOINT`` rather than a full rollback: a retry must not discard work the
    caller already has in this transaction (the booking lock, earlier reads).
    """
    savepoint = db.begin_nested()
    db.add(movement)
    try:
        savepoint.commit()
    except IntegrityError:
        savepoint.rollback()
        replay = _movement_for_key(db, actor_id, key)
        if replay is None:  # pragma: no cover - only reachable on a lost insert
            raise
        return replay
    return None


# --- inward -------------------------------------------------------------------


@dataclass(frozen=True)
class Receipt:
    lot: StockLot
    movement: StockMovement
    # False when the key matched an earlier submission: nothing new was stored.
    created: bool


def _receipt_for_replay(db: Session, movement: StockMovement) -> Receipt:
    """The original receipt a retried key resolves to.

    The lot always exists: a movement is only ever written after its lot is flushed.
    """
    lot = db.get(StockLot, movement.lot_id)
    assert lot is not None, "a movement cannot exist without its lot"
    return Receipt(lot=lot, movement=movement, created=False)


def receive_lot(
    db: Session,
    operator: User,
    *,
    booking_id: int,
    crop: str,
    grade: str,
    quantity_kg: Decimal,
    idempotency_key: str | None = None,
) -> Receipt:
    """Receive a crop lot against the operator's own confirmed booking.

    Checks, in order: the booking is the operator's and confirmed; capacity (both the
    booking's reservation and the warehouse's physical space); then writes the lot and
    its ``in`` movement together. The caller commits.
    """
    replay = _movement_for_key(db, operator.id, idempotency_key)
    if replay is not None:
        return _receipt_for_replay(db, replay)

    booking, warehouse = owned_booking(db, booking_id, operator)
    if booking.status != BookingStatus.CONFIRMED.value:
        raise _conflict(
            f"Only a confirmed booking can receive stock; this one is {booking.status}"
        )

    # Lock before reading any capacity figure: this is what serialises concurrent receipts.
    warehouse = lock_warehouse(db, warehouse.id)

    reserved = Decimal(booking.quantity_kg)
    already = booking_received_kg(db, booking.id)
    if already + quantity_kg > reserved:
        raise _conflict(
            f"This booking reserved {_kg(reserved)} and {_kg(already)} is already received; "
            f"only {_kg(max(reserved - already, ZERO))} can still be received"
        )

    stored = warehouse_stored_kg(db, warehouse.id)
    capacity = Decimal(warehouse.capacity_kg)
    if stored + quantity_kg > capacity:
        raise _conflict(
            f"Not enough physical space: {_kg(stored)} of {_kg(capacity)} is currently "
            f"stored, so only {_kg(max(capacity - stored, ZERO))} can be received"
        )

    lot = StockLot(
        booking_id=booking.id,
        warehouse_id=warehouse.id,
        requester_id=booking.requester_id,
        crop=crop.strip(),
        grade=grade,
        received_kg=quantity_kg,
        received_by=operator.id,
    )
    db.add(lot)
    db.flush()

    movement = StockMovement(
        lot_id=lot.id,
        warehouse_id=warehouse.id,
        booking_id=booking.id,
        requester_id=booking.requester_id,
        direction="in",
        quantity_kg=quantity_kg,
        actor_id=operator.id,
        idempotency_key=idempotency_key,
    )
    replay = _save_movement(db, movement, operator.id, idempotency_key)
    if replay is not None:
        return _receipt_for_replay(db, replay)

    return Receipt(lot=lot, movement=movement, created=True)


# --- outward ------------------------------------------------------------------


def dispatch_lot(
    db: Session,
    operator: User,
    *,
    lot_id: int,
    quantity_kg: Decimal,
    idempotency_key: str | None = None,
) -> Receipt:
    """Dispatch part or all of a lot. Rejects more than this lot still holds."""
    replay = _movement_for_key(db, operator.id, idempotency_key)
    if replay is not None:
        return _receipt_for_replay(db, replay)

    lot = db.get(StockLot, lot_id)
    if lot is None:
        raise _not_found("Stock lot")
    warehouse = db.get(Warehouse, lot.warehouse_id)
    if warehouse is None or warehouse.operator_id != operator.id:
        raise _not_found("Stock lot")

    # Serialise against receipts of the same warehouse before reading the remainder.
    lock_warehouse(db, warehouse.id)
    db.refresh(lot)

    remaining = lot_remaining_kg(db, lot)
    if quantity_kg > remaining:
        raise _conflict(
            f"Only {_kg(max(remaining, ZERO))} of this lot is still in stock; "
            f"{_kg(quantity_kg)} cannot be dispatched"
        )

    movement = StockMovement(
        lot_id=lot.id,
        warehouse_id=lot.warehouse_id,
        booking_id=lot.booking_id,
        requester_id=lot.requester_id,
        direction="out",
        quantity_kg=quantity_kg,
        actor_id=operator.id,
        idempotency_key=idempotency_key,
    )
    replay = _save_movement(db, movement, operator.id, idempotency_key)
    if replay is not None:
        return _receipt_for_replay(db, replay)

    return Receipt(lot=lot, movement=movement, created=True)


# --- reporting ----------------------------------------------------------------


def list_lots(
    db: Session,
    *,
    warehouse_id: int | None = None,
    booking_id: int | None = None,
    requester_id: int | None = None,
    operator_id: int | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[StockLot], int]:
    stmt = select(StockLot)
    if operator_id is not None:
        stmt = stmt.join(Warehouse, Warehouse.id == StockLot.warehouse_id).where(
            Warehouse.operator_id == operator_id
        )
    if warehouse_id is not None:
        stmt = stmt.where(StockLot.warehouse_id == warehouse_id)
    if booking_id is not None:
        stmt = stmt.where(StockLot.booking_id == booking_id)
    if requester_id is not None:
        stmt = stmt.where(StockLot.requester_id == requester_id)

    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    items = list(
        db.scalars(
            stmt.order_by(StockLot.created_at.desc(), StockLot.id.desc()).limit(limit).offset(offset)
        ).all()
    )
    return items, total


def list_movements(
    db: Session,
    *,
    lot_id: int | None = None,
    warehouse_id: int | None = None,
    booking_id: int | None = None,
    requester_id: int | None = None,
    operator_id: int | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[StockMovement], int]:
    stmt = select(StockMovement)
    if operator_id is not None:
        stmt = stmt.join(Warehouse, Warehouse.id == StockMovement.warehouse_id).where(
            Warehouse.operator_id == operator_id
        )
    if lot_id is not None:
        stmt = stmt.where(StockMovement.lot_id == lot_id)
    if warehouse_id is not None:
        stmt = stmt.where(StockMovement.warehouse_id == warehouse_id)
    if booking_id is not None:
        stmt = stmt.where(StockMovement.booking_id == booking_id)
    if requester_id is not None:
        stmt = stmt.where(StockMovement.requester_id == requester_id)

    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    items = list(
        db.scalars(
            stmt.order_by(StockMovement.created_at.desc(), StockMovement.id.desc())
            .limit(limit)
            .offset(offset)
        ).all()
    )
    return items, total


def warehouse_stored(db: Session, warehouse_id: int) -> Decimal:
    return warehouse_stored_kg(db, warehouse_id)


def requester_summary(db: Session, requester_id: int) -> dict:
    """A customer's own storage position: reserved, stored and dispatched, per booking.

    ``reserved_kg`` is the confirmed booking's reservation; ``stored_kg`` is what is
    physically in the warehouse for that booking right now (received minus dispatched);
    ``dispatched_kg`` is everything sent out from it. Scoped to the caller's own bookings.
    """
    bookings = list(
        db.scalars(
            select(WarehouseBooking)
            .where(
                WarehouseBooking.requester_id == requester_id,
                WarehouseBooking.status == BookingStatus.CONFIRMED.value,
            )
            .order_by(WarehouseBooking.id.desc())
        ).all()
    )
    rows = []
    totals = {"reserved_kg": ZERO, "stored_kg": ZERO, "dispatched_kg": ZERO}
    for booking in bookings:
        received = booking_received_kg(db, booking.id)
        dispatched = Decimal(
            db.scalar(
                select(func.coalesce(func.sum(StockMovement.quantity_kg), 0)).where(
                    StockMovement.booking_id == booking.id,
                    StockMovement.direction == "out",
                )
            )
            or 0
        )
        stored = received - dispatched
        rows.append(
            {
                "booking_id": booking.id,
                "warehouse_id": booking.warehouse_id,
                "warehouse_name": booking.warehouse_name,
                "start_date": booking.start_date,
                "end_date": booking.end_date,
                "reserved_kg": Decimal(booking.quantity_kg),
                "received_kg": received,
                "dispatched_kg": dispatched,
                "stored_kg": stored,
            }
        )
        totals["reserved_kg"] += Decimal(booking.quantity_kg)
        totals["stored_kg"] += stored
        totals["dispatched_kg"] += dispatched
    return {"bookings": rows, "totals": totals}


# --- capacity edits -----------------------------------------------------------


def assert_capacity_covers_stock(db: Session, warehouse: Warehouse, new_capacity_kg: Decimal) -> None:
    """Refuse a capacity reduction below the stock physically stored right now."""
    stored = warehouse_stored_kg(db, warehouse.id)
    if new_capacity_kg < stored:
        raise _conflict(
            f"capacity cannot be lower than {_kg(stored)}, the stock currently stored "
            "in this warehouse"
        )
