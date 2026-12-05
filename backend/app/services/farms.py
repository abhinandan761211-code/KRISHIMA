"""Farm and crop-cycle services (Phase 13).

Ownership is enforced here, not only in the route: every lookup is scoped by
``farmer_id`` and a record belonging to someone else is a **404**, so another farmer's
farm ids are never confirmed to exist (the same rule as listings and orders).

Live-area rule
--------------
A farm's *used* area is the sum of its crop cycles that are **not harvested**. A farmer
cannot shrink a farm below the area already under a growing/planned cycle, and cannot
start a new cycle that would push a farm past the land it actually has. Both checks read
the farm row (``SELECT ... FOR UPDATE``), so two parallel edits cannot each fit inside the
same remaining acres.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.activity import india_today
from app.core.crops import SUPPORTED_CROPS, normalize_crop, normalize_district
from app.core.farm import (
    AreaUnit,
    CropStatus,
    normalise_area,
    to_acres,
    validate_dates,
    validate_transition,
)
from app.models.farm import AREA, CropCycle, Farm
from app.models.user import User


class _Unset:
    """Sentinel distinguishing "not provided" from an explicit ``None``."""


UNSET = _Unset()
# Backwards-compatible private alias used inside this module.
_UNSET = UNSET


def _not_found(what: str) -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, detail=f"{what} not found")


def _conflict(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, detail=detail)


def _unprocessable(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=detail)


# --- farms ------------------------------------------------------------------


def lock_farm(db: Session, farm_id: int, farmer: User) -> Farm:
    """Load **this farmer's** farm under a row lock, or 404."""
    farm = db.scalars(
        select(Farm).where(Farm.id == farm_id).with_for_update()
    ).first()
    if farm is None or farm.farmer_id != farmer.id:
        raise _not_found("Farm")
    return farm


def get_farm(db: Session, farm_id: int, farmer: User) -> Farm:
    farm = db.get(Farm, farm_id)
    if farm is None or farm.farmer_id != farmer.id:
        raise _not_found("Farm")
    return farm


def list_farms(db: Session, farmer: User) -> list[Farm]:
    return list(
        db.scalars(
            select(Farm).where(Farm.farmer_id == farmer.id).order_by(Farm.id)
        ).all()
    )


def _parse_area(area: object, unit: AreaUnit) -> tuple[Decimal, Decimal]:
    try:
        value = normalise_area(area)
    except ValueError as exc:
        raise _unprocessable(str(exc)) from exc
    return value, to_acres(value, unit)


def create_farm(
    db: Session,
    farmer: User,
    *,
    name: str,
    village: str,
    district: str,
    area: object,
    area_unit: AreaUnit,
) -> Farm:
    value, acres = _parse_area(area, area_unit)
    district_slug = normalize_district(district)
    existing = db.scalars(
        select(Farm).where(Farm.farmer_id == farmer.id, Farm.name == name)
    ).first()
    if existing is not None:
        raise _conflict(f"You already have a farm named '{name}'")

    farm = Farm(
        farmer_id=farmer.id,
        name=name,
        village=village,
        district=district_slug,
        area=value,
        area_unit=area_unit.value,
        area_acres=acres,
    )
    db.add(farm)
    db.flush()
    return farm


def update_farm(
    db: Session,
    farm: Farm,
    *,
    name: str | None,
    village: str | None,
    district: str | None,
    area: object | None,
    area_unit: AreaUnit | None,
) -> Farm:
    """Edit a farm. The caller holds the farm row lock (``lock_farm``)."""
    if name is not None and name != farm.name:
        clash = db.scalars(
            select(Farm.id).where(
                Farm.farmer_id == farm.farmer_id, Farm.name == name, Farm.id != farm.id
            )
        ).first()
        if clash is not None:
            raise _conflict(f"You already have a farm named '{name}'")
        farm.name = name
    if village is not None:
        farm.village = village
    if district is not None:
        farm.district = normalize_district(district)

    if area is not None or area_unit is not None:
        unit = area_unit or AreaUnit(farm.area_unit)
        value, acres = _parse_area(area if area is not None else farm.area, unit)
        used = used_area_acres(db, farm.id)
        if acres < used:
            raise _conflict(
                f"This farm has {used:f} acres under planned or growing crops; "
                f"the area cannot be reduced below that"
            )
        farm.area = value
        farm.area_unit = unit.value
        farm.area_acres = acres
    return farm


# --- crop cycles ------------------------------------------------------------


def used_area_acres(db: Session, farm_id: int, *, exclude_cycle_id: int | None = None) -> Decimal:
    """Acres under planned or growing crops on a farm (harvested land is free)."""
    conditions = [
        CropCycle.farm_id == farm_id,
        CropCycle.status != CropStatus.HARVESTED.value,
    ]
    if exclude_cycle_id is not None:
        conditions.append(CropCycle.id != exclude_cycle_id)
    total = db.scalar(select(func.coalesce(func.sum(CropCycle.area_acres), 0)).where(*conditions))
    return Decimal(total or 0)


def list_cycles(db: Session, farmer: User, *, farm_id: int | None = None) -> list[CropCycle]:
    conditions = [CropCycle.farmer_id == farmer.id]
    if farm_id is not None:
        conditions.append(CropCycle.farm_id == farm_id)
    return list(
        db.scalars(
            select(CropCycle)
            .where(*conditions)
            .order_by(CropCycle.sowing_date.desc(), CropCycle.id.desc())
        ).all()
    )


def get_cycle(db: Session, cycle_id: int, farmer: User) -> CropCycle:
    cycle = db.get(CropCycle, cycle_id)
    if cycle is None or cycle.farmer_id != farmer.id:
        raise _not_found("Crop cycle")
    return cycle


def _fit_to_farm(
    db: Session, farm: Farm, *, area: Decimal, exclude_cycle_id: int | None = None
) -> None:
    used = used_area_acres(db, farm.id, exclude_cycle_id=exclude_cycle_id)
    if used + area > Decimal(farm.area_acres):
        free = Decimal(farm.area_acres) - used
        raise _conflict(
            f"{farm.name} has {free:f} acres free for planned or growing crops; "
            f"{area:f} acres does not fit"
        )


def create_cycle(
    db: Session,
    farmer: User,
    farm: Farm,
    *,
    crop: str,
    variety: str | None,
    sowing_date: date,
    expected_harvest_date: date | None,
    status_value: CropStatus,
    actual_harvest_date: date | None,
    area: object,
) -> CropCycle:
    """Start a crop cycle under the farmer's own farm (row-locked by the caller)."""
    crop_slug = normalize_crop(crop)
    if crop_slug not in SUPPORTED_CROPS:
        raise _unprocessable(
            f"Unknown crop {crop_slug!r}; see GET /api/v1/listings/crops for the catalogue"
        )
    try:
        area_value = normalise_area(area)
        validate_dates(
            sowing_date=sowing_date,
            expected_harvest_date=expected_harvest_date,
            actual_harvest_date=actual_harvest_date,
        )
    except ValueError as exc:
        raise _unprocessable(str(exc)) from exc

    if status_value == CropStatus.HARVESTED and actual_harvest_date is None:
        raise _unprocessable("Marking a cycle harvested needs the actual harvest date")
    if status_value != CropStatus.HARVESTED and actual_harvest_date is not None:
        raise _unprocessable("An actual harvest date is only recorded on a harvested cycle")

    cycle_acres = to_acres(area_value, AreaUnit(farm.area_unit))
    if status_value != CropStatus.HARVESTED:
        _fit_to_farm(db, farm, area=cycle_acres)

    cycle = CropCycle(
        farm_id=farm.id,
        farmer_id=farmer.id,
        crop=crop_slug,
        variety=variety,
        sowing_date=sowing_date,
        expected_harvest_date=expected_harvest_date,
        actual_harvest_date=actual_harvest_date,
        status=status_value.value,
        area=area_value,
        area_acres=cycle_acres,
    )
    db.add(cycle)
    db.flush()
    return cycle


def update_cycle(
    db: Session,
    cycle: CropCycle,
    *,
    expected_harvest_date: date | None | _Unset = UNSET,
    status_value: CropStatus | None = None,
    actual_harvest_date: date | None | _Unset = UNSET,
    crop: str | None = None,
    variety: str | None = None,
) -> CropCycle:
    """Edit a cycle or advance its status. The caller holds the farm row lock."""
    new_status = status_value.value if status_value is not None else cycle.status
    if status_value is not None:
        try:
            validate_transition(cycle.status, new_status)
        except ValueError as exc:
            raise _conflict(str(exc)) from exc

    expected = (
        expected_harvest_date
        if isinstance(expected_harvest_date, date) or expected_harvest_date is None
        else cycle.expected_harvest_date
    )

    if new_status == CropStatus.HARVESTED.value:
        actual = (
            actual_harvest_date
            if isinstance(actual_harvest_date, date) or actual_harvest_date is None
            else cycle.actual_harvest_date
        )
        # Marking harvested without an explicit date means "today" — the India calendar
        # date, using the same helper as the Crop Calendar. Using the UTC date here would
        # record yesterday's harvest between 00:00 and 05:30 IST.
        actual = actual or india_today()
    else:
        actual = None

    try:
        validate_dates(
            sowing_date=cycle.sowing_date,
            expected_harvest_date=expected,
            actual_harvest_date=actual,
        )
    except ValueError as exc:
        raise _unprocessable(str(exc)) from exc

    if crop is not None:
        cycle.crop = normalize_crop(crop)
    if variety is not None:
        cycle.variety = variety
    cycle.expected_harvest_date = expected
    cycle.actual_harvest_date = actual
    cycle.status = new_status
    db.flush()
    return cycle


