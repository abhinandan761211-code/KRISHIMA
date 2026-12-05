"""Transporter vehicles and assigning one to a shipment (Phase 32).

Vehicle management is owner-scoped: a transporter only ever sees or edits their own fleet,
and another transporter's vehicle is a **404**, never a 403, so ids stay unconfirmed.

Assigning a vehicle to a shipment:

* only the **assigned** transporter may do it;
* the vehicle must be theirs and **active** (paused vehicles are refused);
* its capacity must cover the shipment's weight;
* only **before pickup** — ``assigned`` is the last state that can change;
* the shipment row is locked using the app's existing order-then-shipment order, so a
  pickup and a vehicle change cannot interleave.

The vehicle's details are copied onto the shipment at assignment, so a completed shipment
keeps what actually made the trip.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.order_status import ShipmentStatus
from app.models.order import Order, Shipment
from app.models.user import User
from app.models.vehicle import Vehicle

# The last shipment state in which the vehicle may still change.
ASSIGNABLE_STATUSES = (ShipmentStatus.ASSIGNED.value,)


def _not_found(what: str) -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, detail=f"{what} not found")


def _conflict(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, detail=detail)


def normalise_registration(value: str) -> str:
    """Upper-case with single spaces: ``mh 15 ab1234`` -> ``MH 15 AB1234``."""
    return " ".join(value.upper().split())


# --- vehicle management -------------------------------------------------------


def owned_vehicle(db: Session, vehicle_id: int, transporter: User) -> Vehicle:
    vehicle = db.get(Vehicle, vehicle_id)
    if vehicle is None or vehicle.transporter_id != transporter.id:
        raise _not_found("Vehicle")
    return vehicle


def list_vehicles(
    db: Session, transporter: User, *, include_paused: bool = True
) -> list[Vehicle]:
    stmt = select(Vehicle).where(Vehicle.transporter_id == transporter.id)
    if not include_paused:
        stmt = stmt.where(Vehicle.is_active.is_(True))
    return list(db.scalars(stmt.order_by(Vehicle.id.desc())).all())


def create_vehicle(
    db: Session,
    transporter: User,
    *,
    registration_number: str,
    vehicle_type: str,
    capacity_kg: Decimal,
) -> Vehicle:
    registration = normalise_registration(registration_number)
    # A registration number identifies one physical vehicle, so it is unique across the
    # fleet. Check first for a clear message; the unique constraint is the backstop.
    clash = db.scalars(
        select(Vehicle).where(Vehicle.registration_number == registration)
    ).first()
    if clash is not None:
        raise _conflict(f"Vehicle {registration} is already registered")
    if clash is not None and clash.transporter_id != transporter.id:  # pragma: no cover
        raise _conflict(f"Vehicle {registration} is already registered")

    vehicle = Vehicle(
        transporter_id=transporter.id,
        registration_number=registration,
        vehicle_type=vehicle_type,
        capacity_kg=capacity_kg,
        is_active=True,
    )
    db.add(vehicle)
    db.flush()
    return vehicle


def update_vehicle(
    db: Session,
    transporter: User,
    vehicle_id: int,
    *,
    registration_number: str | None = None,
    vehicle_type: str | None = None,
    capacity_kg: Decimal | None = None,
    is_active: bool | None = None,
) -> Vehicle:
    """Edit or pause a vehicle. Pausing is how a vehicle is retired; rows are kept."""
    vehicle = owned_vehicle(db, vehicle_id, transporter)

    if registration_number is not None:
        registration = normalise_registration(registration_number)
        if registration != vehicle.registration_number:
            clash = db.scalars(
                select(Vehicle.id).where(Vehicle.registration_number == registration)
            ).first()
            if clash is not None:
                raise _conflict(f"Vehicle {registration} is already registered")
            vehicle.registration_number = registration
    if vehicle_type is not None:
        vehicle.vehicle_type = vehicle_type
    if capacity_kg is not None:
        vehicle.capacity_kg = capacity_kg
    if is_active is not None:
        vehicle.is_active = is_active
    db.flush()
    return vehicle


# --- shipment assignment ------------------------------------------------------


def _locked_shipment_for(db: Session, shipment_id: int, transporter: User) -> Shipment:
    """The caller's own shipment, locked in the app's global order (order, then shipment).

    Uses ``lock_order`` so this cannot deadlock against a concurrent cancellation, and
    **refreshes the row after taking the lock**: the status may have moved while this
    transaction was waiting, and validating a stale copy is exactly how a vehicle change
    could slip past a pickup.
    """
    from app.api.v1.orders import lock_order

    peek = db.get(Shipment, shipment_id)
    if peek is None or peek.transporter_id != transporter.id:
        # Only the assigned transporter may assign a vehicle; others get 404.
        raise _not_found("Shipment")
    lock_order(db, peek.order_id)

    shipment = db.scalars(
        select(Shipment).where(Shipment.id == shipment_id).with_for_update()
    ).first()
    if shipment is None or shipment.transporter_id != transporter.id:
        raise _not_found("Shipment")
    # Re-read under the lock, matching ``advance_shipment``.
    db.refresh(shipment)
    return shipment


def assign_vehicle(
    db: Session,
    transporter: User,
    *,
    shipment_id: int,
    vehicle_id: int,
    now: datetime | None = None,
) -> Shipment:
    """Link one of the transporter's active vehicles to their shipment.

    Capacity, ownership and state are all checked **under the shipment lock**, so a
    pickup cannot slip in between the check and the write.
    """
    shipment = _locked_shipment_for(db, shipment_id, transporter)

    vehicle = owned_vehicle(db, vehicle_id, transporter)
    if not vehicle.is_active:
        raise _conflict(
            f"Vehicle {vehicle.registration_number} is paused; resume it before assigning it"
        )

    if shipment.status not in ASSIGNABLE_STATUSES:
        raise _conflict(
            f"A vehicle can only be assigned before pickup; this shipment is {shipment.status}"
        )

    order = db.get(Order, shipment.order_id)
    if order is None:  # pragma: no cover - FK guarantees it
        raise _not_found("Order")

    required = Decimal(order.quantity_kg)
    capacity = Decimal(vehicle.capacity_kg)
    if capacity < required:
        raise _conflict(
            f"Vehicle {vehicle.registration_number} carries {capacity:f} kg, "
            f"but this shipment is {required:f} kg"
        )

    # Snapshot the details onto the shipment: a completed shipment keeps what made the
    # trip even if the vehicle is later edited or paused.
    shipment.vehicle_id = vehicle.id
    shipment.vehicle_registration_number = vehicle.registration_number
    shipment.vehicle_type = vehicle.vehicle_type
    shipment.vehicle_capacity_kg = capacity
    shipment.vehicle_assigned_at = now or datetime.now(UTC)
    db.flush()
    return shipment


def clear_vehicle(db: Session, transporter: User, *, shipment_id: int) -> Shipment:
    """Remove the vehicle from a shipment, before pickup."""
    shipment = _locked_shipment_for(db, shipment_id, transporter)
    if shipment.status not in ASSIGNABLE_STATUSES:
        raise _conflict(
            f"The vehicle can only change before pickup; this shipment is {shipment.status}"
        )
    shipment.vehicle_id = None
    shipment.vehicle_registration_number = None
    shipment.vehicle_type = None
    shipment.vehicle_capacity_kg = None
    shipment.vehicle_assigned_at = None
    db.flush()
    return shipment
