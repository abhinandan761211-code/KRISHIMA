"""Equipment maintenance: scheduling, cancelling, and how it affects availability.

Locking reuses the single equipment row lock (:func:`services.equipment.lock_equipment`).
Scheduling maintenance and confirming a rental both take it **first**, so for overlapping
dates only one can succeed:

* maintenance schedules → sees no *confirmed* rental to clash with → inserts the block;
* the rental confirmation then sees the new block and is refused (or vice versa).

Dates are half-open ``[start, end)``, like rentals, so adjacent periods do not conflict:
a block ending on 10 Dec does not stop a rental starting on 10 Dec.

A **cancelled** block stops blocking but stays in the owner's history, and cancelling
releases the dates immediately.
"""

from __future__ import annotations

from datetime import UTC, date, datetime

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.equipment import ranges_overlap
from app.models.equipment import Equipment, EquipmentRental
from app.models.equipment_maintenance import EquipmentMaintenance
from app.models.user import User

SCHEDULED = "scheduled"
CANCELLED = "cancelled"


def _conflict(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, detail=detail)


def _not_found(what: str = "Equipment") -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, detail=f"{what} not found")


# --- queries ------------------------------------------------------------------


def scheduled_overlaps(
    db: Session,
    equipment_id: int,
    start: date,
    end: date,
    *,
    exclude_id: int | None = None,
) -> list[EquipmentMaintenance]:
    """Active (scheduled) maintenance blocks overlapping ``[start, end)``."""
    stmt = select(EquipmentMaintenance).where(
        EquipmentMaintenance.equipment_id == equipment_id,
        EquipmentMaintenance.status == SCHEDULED,
        EquipmentMaintenance.start_date < end,
        EquipmentMaintenance.end_date > start,
    )
    if exclude_id is not None:
        stmt = stmt.where(EquipmentMaintenance.id != exclude_id)
    return list(db.scalars(stmt).all())


def maintenance_ranges(
    db: Session, equipment_id: int, *, within_start: date, within_end: date
) -> list[dict[str, object]]:
    """Scheduled blocks for availability display.

    Deliberately carries **no reason**: a renter may see that the machine is unavailable,
    never why. Owner-facing endpoints return the full record separately.
    """
    stmt = (
        select(EquipmentMaintenance.start_date, EquipmentMaintenance.end_date)
        .where(
            EquipmentMaintenance.equipment_id == equipment_id,
            EquipmentMaintenance.status == SCHEDULED,
            EquipmentMaintenance.start_date < within_end,
            EquipmentMaintenance.end_date > within_start,
        )
        .order_by(EquipmentMaintenance.start_date)
    )
    return [{"start_date": s, "end_date": e} for s, e in db.execute(stmt).all()]


def is_under_maintenance(db: Session, equipment_id: int, start: date, end: date) -> bool:
    return bool(scheduled_overlaps(db, equipment_id, start, end))


def assert_not_under_maintenance(
    db: Session, equipment_id: int, start: date, end: date
) -> None:
    """Raise 409 when the machine is under maintenance for part of ``[start, end)``."""
    clashes = scheduled_overlaps(db, equipment_id, start, end)
    if clashes:
        block = clashes[0]
        raise _conflict(
            "This machine is under maintenance "
            f"({block.start_date.isoformat()} → {block.end_date.isoformat()}); "
            "choose different dates"
        )


# --- owner actions ------------------------------------------------------------


def owned_equipment(db: Session, equipment_id: int, owner: User) -> Equipment:
    equipment = db.get(Equipment, equipment_id)
    if equipment is None or equipment.owner_id != owner.id:
        raise _not_found()
    return equipment


def schedule_maintenance(
    db: Session,
    owner: User,
    *,
    equipment_id: int,
    reason: str,
    start: date,
    end: date,
) -> EquipmentMaintenance:
    """Block dates on the owner's own machine.

    Takes the equipment lock first, so it cannot interleave with a rental confirmation for
    overlapping dates. Raises 409 for an overlapping confirmed rental or an existing
    active block. The caller commits.
    """
    from app.services.equipment import confirmed_overlaps, lock_equipment

    if end <= start:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="end_date must be after start_date (start inclusive, end exclusive)",
        )

    # Ownership first (404 for a stranger), then the shared row lock.
    equipment = owned_equipment(db, equipment_id, owner)
    equipment = lock_equipment(db, equipment.id)

    rented = confirmed_overlaps(db, equipment.id, start, end)
    if rented:
        other = rented[0]
        raise _conflict(
            "These dates are booked on this machine "
            f"({other.start_date.isoformat()} → {other.end_date.isoformat()}); "
            "maintenance cannot overlap a confirmed rental"
        )

    blocks = scheduled_overlaps(db, equipment.id, start, end)
    if blocks:
        other = blocks[0]
        raise _conflict(
            "This machine already has maintenance "
            f"({other.start_date.isoformat()} → {other.end_date.isoformat()}) "
            "for some of these dates"
        )

    block = EquipmentMaintenance(
        equipment_id=equipment.id,
        owner_id=owner.id,
        reason=reason.strip(),
        start_date=start,
        end_date=end,
        status=SCHEDULED,
    )
    db.add(block)
    db.flush()
    return block


def cancel_maintenance(
    db: Session, owner: User, *, maintenance_id: int
) -> EquipmentMaintenance:
    """Cancel a block, releasing its dates. The row stays as history."""
    block = db.get(EquipmentMaintenance, maintenance_id)
    if block is None or block.owner_id != owner.id:
        raise _not_found("Maintenance block")

    from app.services.equipment import lock_equipment

    lock_equipment(db, block.equipment_id)
    db.refresh(block)

    if block.status == CANCELLED:
        # Idempotent: repeating a cancel changes nothing.
        return block

    block.status = CANCELLED
    block.cancelled_at = datetime.now(UTC)
    db.flush()
    return block


def list_blocks(
    db: Session,
    *,
    equipment_id: int | None = None,
    owner_id: int | None = None,
    include_cancelled: bool = True,
) -> list[EquipmentMaintenance]:
    stmt = select(EquipmentMaintenance)
    if equipment_id is not None:
        stmt = stmt.where(EquipmentMaintenance.equipment_id == equipment_id)
    if owner_id is not None:
        stmt = stmt.where(EquipmentMaintenance.owner_id == owner_id)
    if not include_cancelled:
        stmt = stmt.where(EquipmentMaintenance.status == SCHEDULED)
    return list(
        db.scalars(
            stmt.order_by(
                EquipmentMaintenance.start_date.desc(), EquipmentMaintenance.id.desc()
            )
        ).all()
    )


__all__ = [
    "assert_not_under_maintenance",
    "cancel_maintenance",
    "is_under_maintenance",
    "list_blocks",
    "maintenance_ranges",
    "owned_equipment",
    "ranges_overlap",
    "schedule_maintenance",
    "scheduled_overlaps",
]
