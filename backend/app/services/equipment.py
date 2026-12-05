"""Equipment rental lifecycle: availability, confirmation, cancellation (Phase 5C).

Lock ordering
-------------
Every decision for a machine takes a single lock: ``SELECT ... FOR UPDATE`` on the
**equipment** row. Confirmation, cancellation, and status changes (pause/resume) all
take it first, so they serialise against each other.

Because each listing is one physical machine, a confirmed rental occupies the whole
calendar for its dates. Confirmation therefore:

1. locks the equipment row,
2. re-checks the listing is active,
3. looks for any other **confirmed** rental overlapping ``[start, end)``,
4. only then marks this one confirmed.

The overlap query uses half-open comparison (``start < :end AND end > :start``), so a
rental may begin on the day the previous one ends.
"""

from datetime import UTC, date, datetime
from decimal import Decimal

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.activity import india_today
from app.core.equipment import RentalStatus, rental_days, ranges_overlap
from app.models.equipment import Equipment, EquipmentRental
from app.services import equipment_maintenance as maintenance_service


def today_utc() -> date:
    """The single definition of "today" for equipment business-date rules.

    This is the **Asia/Kolkata** calendar date, via the same ``india_today`` helper the
    Crop Calendar, hiring, attendance and wages use, so a machine cannot be bookable on a
    day that other parts of the app call "yesterday".

    Only *business dates* use it. Event timestamps (``confirmed_at``, ``cancelled_at``)
    stay UTC instants.
    """
    return india_today()


def quote_total(daily_rate: Decimal, days: int) -> Decimal:
    return (daily_rate * Decimal(days)).quantize(Decimal("0.01"))


def quote_hourly(hourly_rate: Decimal, hours: int, minimum_hours: int | None) -> Decimal:
    """Billable hours apply the minimum block, then price at the hourly rate."""
    billable = max(hours, minimum_hours or 0)
    return (hourly_rate * Decimal(billable)).quantize(Decimal("0.01"))


def lock_equipment(db: Session, equipment_id: int) -> Equipment:
    """Lock the machine row — the one lock used by confirm, cancel, and status changes."""
    equipment = db.scalars(
        select(Equipment).where(Equipment.id == equipment_id).with_for_update()
    ).first()
    if equipment is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Equipment not found")
    return equipment


def confirmed_overlaps(
    db: Session,
    equipment_id: int,
    start: date,
    end: date,
    *,
    exclude_rental_id: int | None = None,
) -> list[EquipmentRental]:
    """Confirmed rentals on this machine overlapping ``[start, end)``."""
    stmt = select(EquipmentRental).where(
        EquipmentRental.equipment_id == equipment_id,
        EquipmentRental.status == RentalStatus.CONFIRMED.value,
        EquipmentRental.start_date < end,
        EquipmentRental.end_date > start,
    )
    if exclude_rental_id is not None:
        stmt = stmt.where(EquipmentRental.id != exclude_rental_id)
    return list(db.scalars(stmt).all())


def booked_ranges(
    db: Session, equipment_id: int, *, within_start: date, within_end: date
) -> list[tuple[date, date]]:
    """Confirmed date ranges for availability display (no renter details)."""
    stmt = select(EquipmentRental.start_date, EquipmentRental.end_date).where(
        EquipmentRental.equipment_id == equipment_id,
        EquipmentRental.status == RentalStatus.CONFIRMED.value,
        EquipmentRental.start_date < within_end,
        EquipmentRental.end_date > within_start,
    )
    return [(r[0], r[1]) for r in db.execute(stmt).all()]


def is_available(
    db: Session, equipment_id: int, start: date, end: date, *, exclude_rental_id: int | None = None
) -> bool:
    return not confirmed_overlaps(db, equipment_id, start, end, exclude_rental_id=exclude_rental_id)


def confirm_rental(
    db: Session, rental: EquipmentRental, owner_id: int
) -> EquipmentRental:
    """Confirm a requested rental, reserving the dates exactly once.

    Must be called inside a transaction; the caller commits.
    """
    if rental.status == RentalStatus.CONFIRMED.value:
        # Idempotent: repeating a successful confirmation changes nothing.
        return rental
    if rental.status == RentalStatus.CANCELLED.value:
        raise HTTPException(
            status.HTTP_409_CONFLICT, detail="Rental was cancelled and cannot be confirmed"
        )

    equipment = lock_equipment(db, rental.equipment_id)
    if equipment.owner_id != owner_id:  # pragma: no cover - checked by the router
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Rental not found")
    if equipment.status != "active":
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail="Equipment is paused; new confirmations are not allowed",
        )

    conflicts = confirmed_overlaps(
        db,
        rental.equipment_id,
        rental.start_date,
        rental.end_date,
        exclude_rental_id=rental.id,
    )
    if conflicts:
        other = conflicts[0]
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail=(
                "These dates are already booked on this machine "
                f"({other.start_date.isoformat()} → {other.end_date.isoformat()})"
            ),
        )

    # Maintenance is held under the same equipment lock, so a block scheduled before this
    # confirmation is visible here and wins the race for overlapping dates.
    from app.services.equipment_maintenance import assert_not_under_maintenance

    assert_not_under_maintenance(
        db, rental.equipment_id, rental.start_date, rental.end_date
    )

    rental.status = RentalStatus.CONFIRMED.value
    rental.confirmed_at = datetime.now(UTC)
    db.flush()
    return rental


def cancel_rental(
    db: Session, rental: EquipmentRental, cancelled_by: str, *, today: date | None = None
) -> EquipmentRental:
    """Cancel a confirmed rental before its start date, releasing the dates once."""
    if rental.status == RentalStatus.CANCELLED.value:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="Rental is already cancelled")
    if rental.status == RentalStatus.COMPLETED.value:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="Rental already completed")

    # Lock before deciding, so a cancel cannot interleave with a confirmation.
    lock_equipment(db, rental.equipment_id)
    db.refresh(rental)

    today = today or today_utc()
    if rental.start_date <= today:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail=(
                "Rentals can only be cancelled before the start date "
                f"({rental.start_date.isoformat()})"
            ),
        )

    rental.status = RentalStatus.CANCELLED.value
    rental.cancelled_at = datetime.now(UTC)
    rental.cancelled_by = cancelled_by
    db.flush()
    return rental


def complete_rental(
    db: Session,
    rental: EquipmentRental,
    completed_by: str,
    *,
    today: date | None = None,
) -> EquipmentRental:
    """Close a confirmed rental on its return, freeing the dates for other renters.

    Marking a rental complete releases the calendar because only ``confirmed`` rentals block
    it — so an unrelated future reservation is untouched. Completion is only possible once
    the start date has arrived (the machine must have been in use). Idempotent.
    """
    if rental.status == RentalStatus.COMPLETED.value:
        return rental  # idempotent
    if rental.status == RentalStatus.CANCELLED.value:
        raise HTTPException(
            status.HTTP_409_CONFLICT, detail="A cancelled rental cannot be completed"
        )
    if rental.status != RentalStatus.CONFIRMED.value:
        raise HTTPException(
            status.HTTP_409_CONFLICT, detail="Only a confirmed rental can be completed"
        )

    lock_equipment(db, rental.equipment_id)
    db.refresh(rental)
    if rental.status != RentalStatus.CONFIRMED.value:  # pragma: no cover - lock re-read
        return rental

    today = today or today_utc()
    if rental.start_date > today:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail=(
                "A rental can only be completed once it has started "
                f"({rental.start_date.isoformat()})"
            ),
        )

    rental.status = RentalStatus.COMPLETED.value
    rental.completed_at = datetime.now(UTC)
    db.flush()
    return rental


def assert_bookable(db: Session, equipment: Equipment, start: date, end: date) -> None:
    """Raise 409 when a machine already has a confirmed rental in the window."""
    conflicts = confirmed_overlaps(db, equipment.id, start, end)
    if conflicts:
        other = conflicts[0]
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail=(
                "These dates are already booked on this machine "
                f"({other.start_date.isoformat()} → {other.end_date.isoformat()}); "
                "choose different dates"
            ),
        )


__all__ = [
    "assert_bookable",
    "booked_ranges",
    "cancel_rental",
    "complete_rental",
    "confirm_rental",
    "confirmed_overlaps",
    "is_available",
    "lock_equipment",
    "quote_hourly",
    "quote_total",
    "rental_days",
    "ranges_overlap",
    "today_utc",
]
