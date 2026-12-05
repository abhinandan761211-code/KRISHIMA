"""Harvest lot services (Phase 15).

Ownership is enforced here, not only in the route: every lookup is scoped by
``farmer_id`` and a lot belonging to somebody else is a **404**, so another farmer's lot
ids are never confirmed to exist (the same rule as farms, listings and orders).

Stock accounting
----------------
Listings draw their stock from a lot. Three helpers keep a lot's ``allocated_kg`` exact:

* :func:`allocate` — take ``kg`` from a lot when a linked listing is created. One atomic
  ``UPDATE ... WHERE quantity_kg - allocated_kg >= :kg``; the caller holds the lot row
  lock, so two concurrent listings for the same lot cannot both fit. Overdraw is a 409.
* :func:`reallocate` — adjust a lot's reservation by a delta when a listing is edited.
* :func:`release` — give back whatever stock a listing no longer holds.

All of them treat ``allocated_kg`` as "kg held by live listings", so a lot's
``available_kg`` is always ``quantity_kg - allocated_kg``.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from fastapi import HTTPException, status
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.activity import india_today
from app.core.crops import normalize_crop
from app.core.harvest import normalise_quantity, validate_harvest_date
from app.core.units import QuantityUnit, to_kg
from app.models.crop_listing import CropListing
from app.models.farm import CropCycle, Farm
from app.models.harvest import HarvestLot
from app.models.user import User


def _not_found(what: str = "Harvest lot") -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, detail=f"{what} not found")


def _conflict(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, detail=detail)


def _unprocessable(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=detail)


# --- reads and ownership ----------------------------------------------------


def get_lot(db: Session, lot_id: int, farmer: User) -> HarvestLot:
    lot = db.get(HarvestLot, lot_id)
    if lot is None or lot.farmer_id != farmer.id:
        raise _not_found()
    return lot


def list_lots(
    db: Session, farmer: User, *, cycle_id: int | None = None
) -> list[HarvestLot]:
    conditions = [HarvestLot.farmer_id == farmer.id]
    if cycle_id is not None:
        conditions.append(HarvestLot.cycle_id == cycle_id)
    return list(
        db.scalars(
            select(HarvestLot)
            .where(*conditions)
            .order_by(HarvestLot.harvest_date.desc(), HarvestLot.id.desc())
        ).all()
    )


def live_listings(db: Session, lot_id: int) -> list[CropListing]:
    """Active listings that currently hold stock from this lot."""
    return list(
        db.scalars(
            select(CropListing).where(
                CropListing.harvest_lot_id == lot_id,
                CropListing.status == "active",
            )
        ).all()
    )


# --- writing ----------------------------------------------------------------


def create_lot(
    db: Session,
    farmer: User,
    *,
    cycle_id: int,
    grade: str,
    quantity: object,
    unit: QuantityUnit,
    harvest_date: date,
    notes: str | None,
) -> HarvestLot:
    """Record a harvest against one of the farmer's own crop cycles."""
    cycle = db.get(CropCycle, cycle_id)
    if cycle is None or cycle.farmer_id != farmer.id:
        raise _not_found("Crop cycle")

    try:
        quantity_value = normalise_quantity(quantity)
        validate_harvest_date(harvest_date, today=india_today())
    except ValueError as exc:
        raise _unprocessable(str(exc)) from exc

    quantity_kg = to_kg(quantity_value, unit)
    lot = HarvestLot(
        cycle_id=cycle.id,
        farmer_id=farmer.id,
        crop=normalize_crop(cycle.crop),
        grade=grade,
        harvest_date=harvest_date,
        quantity_kg=quantity_kg,
        input_quantity=quantity_value,
        input_unit=unit.value,
        allocated_kg=Decimal("0"),
        notes=notes,
    )
    db.add(lot)
    db.flush()
    return lot


# --- left joins for display -------------------------------------------------


def farm_and_cycle(db: Session, lot: HarvestLot) -> tuple[str | None, str | None]:
    row = db.execute(
        select(Farm.name, CropCycle.variety)
        .join(CropCycle, CropCycle.farm_id == Farm.id)
        .where(CropCycle.id == lot.cycle_id)
    ).first()
    if row is None:
        return None, None
    return row[0], row[1]


# --- lot stock accounting (used by listings) --------------------------------


def allocate(db: Session, lot_id: int, kg: Decimal) -> None:
    """Reserve ``kg`` from a lot for a new listing, or raise 409.

    The caller must hold the lot row lock (:func:`lock_lot`); this statement is then an
    atomic check-and-deduct that cannot overdraw even if that assumption is ever broken.
    """
    result = db.execute(
        update(HarvestLot)
        .where(
            HarvestLot.id == lot_id,
            HarvestLot.quantity_kg - HarvestLot.allocated_kg >= kg,
        )
        .values(allocated_kg=HarvestLot.allocated_kg + kg)
        .returning(HarvestLot.quantity_kg, HarvestLot.allocated_kg)
    ).first()
    if result is None:
        lot = db.get(HarvestLot, lot_id)
        available = (
            Decimal(lot.quantity_kg) - Decimal(lot.allocated_kg) if lot is not None else Decimal(0)
        )
        raise _conflict(
            f"Only {available} kg is available to list from this harvest lot; "
            f"{kg} kg was requested"
        )


def reallocate(db: Session, lot_id: int, delta: Decimal) -> None:
    """Adjust a lot's reservation by ``delta`` (positive grows, negative shrinks)."""
    if delta == 0:
        return
    if delta > 0:
        allocate(db, lot_id, delta)
        return
    result = db.execute(
        update(HarvestLot)
        .where(HarvestLot.id == lot_id, HarvestLot.allocated_kg + delta >= 0)
        .values(allocated_kg=HarvestLot.allocated_kg + delta)
        .returning(HarvestLot.allocated_kg)
    ).first()
    if result is None:  # pragma: no cover - guarded by the caller's bookkeeping
        raise _conflict("Could not release stock: the harvest lot allocation is already zero")


def release(db: Session, lot_id: int, kg: Decimal) -> None:
    """Give ``kg`` of a lot's reservation back (closing a listing, shrinking one)."""
    reallocate(db, lot_id, -kg)


def allocated_for(db: Session, listing_ids: list[int]) -> dict[int, Decimal]:
    """``{listing_id: allocated_kg}`` for the given listings (one query)."""
    if not listing_ids:
        return {}
    rows = db.execute(
        select(CropListing.id, CropListing.allocated_kg).where(CropListing.id.in_(listing_ids))
    ).all()
    return {row[0]: Decimal(row[1]) for row in rows}


def lock_lot(db: Session, lot_id: int) -> HarvestLot | None:
    """Lock a lot row for allocation; returns None if it vanished (FK keeps it alive)."""
    return db.scalars(
        select(HarvestLot).where(HarvestLot.id == lot_id).with_for_update()
    ).first()


# --- "available to list" for the UI -----------------------------------------


def lot_available_today(db: Session, farmer: User) -> Decimal:
    """Total kg the farmer can list right now, summed over all their lots."""
    total = db.scalar(
        select(func.coalesce(func.sum(HarvestLot.quantity_kg - HarvestLot.allocated_kg), 0)).where(
            HarvestLot.farmer_id == farmer.id
        )
    )
    return Decimal(total or 0)


def latest_lot_for_cycle(db: Session, cycle_id: int) -> HarvestLot | None:
    return db.scalars(
        select(HarvestLot)
        .where(HarvestLot.cycle_id == cycle_id)
        .order_by(HarvestLot.harvest_date.desc(), HarvestLot.id.desc())
    ).first()


__all__ = [
    "allocate",
    "allocated_for",
    "create_lot",
    "farm_and_cycle",
    "get_lot",
    "latest_lot_for_cycle",
    "list_lots",
    "live_listings",
    "lock_lot",
    "lot_available_today",
    "reallocate",
    "release",
]
