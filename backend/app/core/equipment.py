"""Equipment rental rules (Phase 5C).

Each listing is **one physical machine**, so availability is exclusive: at most one
confirmed rental may cover any given day. Dates are half-open ``[start_date, end_date)``
— a rental may start on the day the previous one ends.
"""

from datetime import date
from enum import StrEnum


class EquipmentType(StrEnum):
    TRACTOR = "tractor"
    HARVESTER = "harvester"
    ROTAVATOR = "rotavator"
    SPRAYER = "sprayer"
    SEED_DRILL = "seed_drill"
    THRESHER = "thresher"
    PUMP = "pump"
    TRAILER = "trailer"
    PLOUGH = "plough"
    CULTIVATOR = "cultivator"
    BALER = "baler"
    DRONE = "drone"


# Equipment whose real cost is an **operator-led service** (a pilot flies the drone and sprays),
# not a machine the farmer drives away. These are quoted per job before booking, rather than
# self-rented by the hour or day. Kept here so the API and the booking gate agree.
OPERATOR_SERVICE_TYPES: frozenset[EquipmentType] = frozenset({EquipmentType.DRONE})


class PricingUnit(StrEnum):
    """How a machine's rate is quoted. Day pricing is the original behaviour."""

    DAY = "day"
    HOUR = "hour"


class EquipmentStatus(StrEnum):
    ACTIVE = "active"
    PAUSED = "paused"


class RentalStatus(StrEnum):
    REQUESTED = "requested"
    CONFIRMED = "confirmed"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


# Only confirmed rentals block the calendar; pending requests and finished rentals do not.
BLOCKING_STATUSES = (RentalStatus.CONFIRMED.value,)


def rental_days(start: date, end: date) -> int:
    """Number of rental days for a half-open range."""
    return (end - start).days


def ranges_overlap(a_start: date, a_end: date, b_start: date, b_end: date) -> bool:
    """Half-open overlap. Adjacent ranges (``a_end == b_start``) do not overlap."""
    return a_start < b_end and b_start < a_end
