"""Warehouse capacity arithmetic and booking status machine (Phase 5A).

Dates are **half-open**: a booking runs ``[start_date, end_date)``. The start day is
inclusive, the end day is exclusive, so ``2026-12-01 -> 2026-12-02`` occupies exactly
one night and two such bookings back-to-back do **not** overlap.

Capacity is the peak *concurrent* occupancy: for any day, the sum of quantities of
confirmed bookings covering that day. A warehouse with 500 kg and two 300 kg bookings
on consecutive non-overlapping days has a peak of 300 kg, leaving 200 kg free on
each day.
"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from enum import StrEnum


class StorageType(StrEnum):
    DRY = "dry"
    COLD = "cold"


class BookingStatus(StrEnum):
    REQUESTED = "requested"
    CONFIRMED = "confirmed"
    CANCELLED = "cancelled"


# Bookings that occupy capacity.
OCCUPYING_STATUSES = (BookingStatus.CONFIRMED.value,)


@dataclass(frozen=True)
class Occupancy:
    """Result of laying bookings onto the calendar."""

    peak_kg: Decimal
    # date -> total kg occupied on that date
    per_day: dict[date, Decimal]

    def free_kg(self, capacity_kg: Decimal) -> Decimal:
        return capacity_kg - self.peak_kg

    def blocked_days(self, capacity_kg: Decimal, needed_kg: Decimal) -> list[date]:
        """Days where this booking would exceed capacity, if it were added."""
        return sorted(d for d, used in self.per_day.items() if used + needed_kg > capacity_kg)


def intervals_overlap(
    a_start: date, a_end: date, b_start: date, b_end: date
) -> bool:
    """Do half-open intervals ``[a_start, a_end)`` and ``[b_start, b_end)`` overlap?"""
    return a_start < b_end and b_start < a_end


def compute_occupancy(
    bookings: list[tuple[date, date, Decimal]],
    *,
    within_start: date | None = None,
    within_end: date | None = None,
) -> Occupancy:
    """Compute concurrent occupancy for half-open ``(start, end, quantity)`` ranges.

    ``within_start``/``within_end`` optionally clip the calendar when summarising a
    window (the totals are still what matters, not the window itself).
    """
    delta: dict[date, Decimal] = defaultdict(lambda: Decimal("0"))
    for start, end, qty in bookings:
        if end <= start:
            # Defensive: an empty range occupies nothing.
            continue
        delta[start] += qty
        delta[end] -= qty

    # Sweep the change points in date order, carrying the running occupancy across
    # each day between them, so callers can ask "how much is occupied on <day>?".
    per_day: dict[date, Decimal] = {}
    points = sorted(delta)
    running = Decimal("0")
    peak = Decimal("0")
    for i, day in enumerate(points):
        running += delta[day]
        peak = max(peak, running)
        if running <= 0:
            continue
        next_day = points[i + 1] if i + 1 < len(points) else day + timedelta(days=1)
        cursor = day
        while cursor < next_day:
            if within_start and cursor < within_start:
                cursor += timedelta(days=1)
                continue
            if within_end and cursor >= within_end:
                break
            per_day[cursor] = running
            cursor += timedelta(days=1)

    return Occupancy(peak_kg=peak, per_day=per_day)
