"""Farm and crop-cycle rules (Phase 13).

Pure functions and one small vocabulary, so the model ``CHECK`` constraints, the service
and the UI all agree:

* :class:`AreaUnit` — ``acres`` | ``hectares``. Areas are always stored with the unit the
  farmer typed **and** converted to acres for comparison (1 ha = 2.47105 ac).
* :class:`CropStatus` — ``planned`` -> ``growing`` -> ``harvested``. Marking a cycle
  harvested records the real ``actual_harvest_date``; the other states never carry one.
"""

from datetime import date
from decimal import Decimal, InvalidOperation
from enum import StrEnum

# 1 hectare = 2.47105 acres (the value used everywhere in the project).
ACRES_PER_HECTARE = Decimal("2.47105")


class AreaUnit(StrEnum):
    ACRES = "acres"
    HECTARES = "hectares"


AREA_UNITS: tuple[str, ...] = tuple(u.value for u in AreaUnit)


class CropStatus(StrEnum):
    PLANNED = "planned"
    GROWING = "growing"
    HARVESTED = "harvested"


CROP_STATUSES: tuple[str, ...] = tuple(s.value for s in CropStatus)

# Allowed forward moves. Going backwards is allowed only from ``planned``, which is a
# correction (a cycle entered too early), not a reverse of real work.
ALLOWED_STATUS_TRANSITIONS: dict[str, frozenset[str]] = {
    CropStatus.PLANNED.value: frozenset({CropStatus.PLANNED.value, CropStatus.GROWING.value, CropStatus.HARVESTED.value}),
    CropStatus.GROWING.value: frozenset({CropStatus.GROWING.value, CropStatus.HARVESTED.value}),
    CropStatus.HARVESTED.value: frozenset({CropStatus.HARVESTED.value}),
}


def to_acres(area: Decimal, unit: AreaUnit) -> Decimal:
    """Canonical area in acres, rounded to 4 places (1 m² resolution at ~0.4 ha)."""
    if unit == AreaUnit.HECTARES:
        return (area * ACRES_PER_HECTARE).quantize(Decimal("0.0001"))
    return area.quantize(Decimal("0.0001"))


def normalise_area(value: object) -> Decimal:
    """Parse a positive area with at most 3 decimals. Raises ``ValueError``."""
    try:
        area = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("area must be a number") from exc
    if area <= 0:
        raise ValueError("area must be greater than zero")
    if area.as_tuple().exponent < -3:  # type: ignore[operator]
        raise ValueError("area supports at most 3 decimal places")
    return area


def validate_dates(
    *, sowing_date: date, expected_harvest_date: date | None, actual_harvest_date: date | None
) -> None:
    """Raise ``ValueError`` for an impossible date order (the API turns it into 422)."""
    if expected_harvest_date is not None and expected_harvest_date < sowing_date:
        raise ValueError("The expected harvest date cannot be before the sowing date")
    if actual_harvest_date is not None and actual_harvest_date < sowing_date:
        raise ValueError("The harvest date cannot be before the sowing date")


def validate_transition(current: str, target: str) -> None:
    """Raise ``ValueError`` when a status change would move a cycle backwards."""
    if target not in ALLOWED_STATUS_TRANSITIONS.get(current, frozenset()):
        raise ValueError(
            f"A cycle that is '{current}' cannot become '{target}' "
            f"(allowed: {sorted(ALLOWED_STATUS_TRANSITIONS.get(current, ()))})"
        )
