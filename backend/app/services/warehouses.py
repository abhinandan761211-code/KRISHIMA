"""Warehouse booking lifecycle: capacity checks, confirmation, cancellation.

Concurrency strategy (same shape as Phase 3 orders)
---------------------------------------------------
Confirmation takes ``SELECT ... FOR UPDATE`` on the **warehouse** row before it reads
the competing bookings. Every confirmation for that warehouse therefore serialises:
the second waiter re-reads the confirmed set *after* the first has committed, sees the
new occupancy, and fails the capacity check instead of overbooking.

Capacity is measured as the peak *concurrent* occupancy of confirmed bookings over
the requested half-open range — not the sum of all bookings — so bookings on
non-overlapping days legitimately coexist.
"""

from datetime import UTC, date, datetime
from decimal import Decimal

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.capacity import (
    BookingStatus,
    compute_occupancy,
    intervals_overlap,
)
from app.models.user import User
from app.models.warehouse import Warehouse, WarehouseBooking


def today_utc() -> date:
    """The current UTC date — the single definition of \"today\" for booking rules.

    Kept in UTC (not machine-local) so \"is this still the future?\" behaves the same on
    every host; tests patch this function rather than depending on the wall clock.
    """
    return datetime.now(UTC).date()


def booking_days(start: date, end: date) -> int:
    return (end - start).days


def _kg(value: Decimal) -> str:
    """Readable kilograms for user-facing messages: 500.000 -> 500 kg."""
    text = format(value.normalize(), "f")
    return f"{text} kg"


def booking_total(quantity_kg: Decimal, rate: Decimal, days: int) -> Decimal:
    """quantity x rate x nights, rounded to paise."""
    return (quantity_kg * rate * Decimal(days)).quantize(Decimal("0.01"))


def confirmed_ranges(
    db: Session, warehouse_id: int, *, exclude_booking_id: int | None = None
) -> list[tuple[date, date, Decimal]]:
    """Confirmed bookings that could affect capacity for this warehouse."""
    stmt = select(
        WarehouseBooking.start_date, WarehouseBooking.end_date, WarehouseBooking.quantity_kg
    ).where(
        WarehouseBooking.warehouse_id == warehouse_id,
        WarehouseBooking.status == BookingStatus.CONFIRMED.value,
    )
    if exclude_booking_id is not None:
        stmt = stmt.where(WarehouseBooking.id != exclude_booking_id)
    return [(r[0], r[1], r[2]) for r in db.execute(stmt).all()]


def lock_warehouse(db: Session, warehouse_id: int) -> Warehouse:
    """Lock the warehouse row, serialising all capacity decisions for it."""
    warehouse = db.scalars(
        select(Warehouse).where(Warehouse.id == warehouse_id).with_for_update()
    ).first()
    if warehouse is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Warehouse not found")
    return warehouse


def peak_occupancy(db: Session, warehouse_id: int, *, exclude_booking_id: int | None = None) -> Decimal:
    return compute_occupancy(confirmed_ranges(db, warehouse_id, exclude_booking_id=exclude_booking_id)).peak_kg


def ensure_capacity(
    db: Session,
    warehouse: Warehouse,
    start: date,
    end: date,
    quantity_kg: Decimal,
    *,
    exclude_booking_id: int | None = None,
) -> None:
    """Raise 409 unless ``quantity_kg`` fits alongside confirmed bookings.

    Only bookings that actually overlap the requested range are considered; the
    peak is then computed on the union of those plus the candidate.
    """
    overlapping = [
        r
        for r in confirmed_ranges(db, warehouse.id, exclude_booking_id=exclude_booking_id)
        if intervals_overlap(start, end, r[0], r[1])
    ]
    occupancy = compute_occupancy([*overlapping, (start, end, quantity_kg)])
    if occupancy.peak_kg > warehouse.capacity_kg:
        # Existing days are already expanded in `occupancy.per_day`; check each against
        # the remaining headroom to point at the first conflicting date.
        blocked = sorted(
            day for day, used in occupancy.per_day.items() if used > warehouse.capacity_kg
        )
        free = warehouse.capacity_kg - compute_occupancy(overlapping).peak_kg
        day_hint = f" — first conflict on {blocked[0].isoformat()}" if blocked else ""
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail=(
                f"Not enough capacity: only {_kg(max(free, Decimal('0')))} is free during "
                f"this period out of {_kg(warehouse.capacity_kg)}, but {_kg(quantity_kg)} "
                f"was requested{day_hint}"
            ),
        )


def confirm_booking(db: Session, booking: WarehouseBooking, operator: User) -> WarehouseBooking:
    """Confirm a requested booking, reserving capacity exactly once.

    Must be called inside a transaction; the caller commits.
    """
    if booking.status == BookingStatus.CONFIRMED.value:
        # Idempotent: a repeat confirmation is a no-op, never a second reservation.
        return booking
    if booking.status == BookingStatus.CANCELLED.value:
        raise HTTPException(
            status.HTTP_409_CONFLICT, detail="Booking was cancelled and cannot be confirmed"
        )

    warehouse = lock_warehouse(db, booking.warehouse_id)
    if not warehouse.is_active:
        raise HTTPException(
            status.HTTP_409_CONFLICT, detail="Warehouse is inactive; new confirmations are closed"
        )

    ensure_capacity(
        db,
        warehouse,
        booking.start_date,
        booking.end_date,
        booking.quantity_kg,
        exclude_booking_id=booking.id,
    )

    booking.status = BookingStatus.CONFIRMED.value
    booking.confirmed_at = datetime.now(UTC)
    db.flush()
    return booking


def cancel_booking(
    db: Session, booking: WarehouseBooking, actor: User, cancelled_by: str, today: date | None = None
) -> WarehouseBooking:
    """Cancel a booking before its start date, releasing capacity exactly once.

    Must be called inside a transaction; the caller commits.
    """
    today = today or today_utc()
    if booking.status == BookingStatus.CANCELLED.value:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="Booking is already cancelled")
    if booking.start_date <= today:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail=(
                f"Bookings can only be cancelled before the start date "
                f"({booking.start_date.isoformat()})"
            ),
        )

    booking.status = BookingStatus.CANCELLED.value
    booking.cancelled_at = datetime.now(UTC)
    booking.cancelled_by = cancelled_by
    db.flush()
    return booking


def count_confirmed_for_warehouse(db: Session, warehouse_id: int) -> int:
    return (
        db.scalar(
            select(func.count())
            .select_from(WarehouseBooking)
            .where(
                WarehouseBooking.warehouse_id == warehouse_id,
                WarehouseBooking.status == BookingStatus.CONFIRMED.value,
            )
        )
        or 0
    )
