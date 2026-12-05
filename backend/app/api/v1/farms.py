"""Farmer workspace: farms and crop cycles (Phase 13).

| Method | Path | Who |
| --- | --- | --- |
| `GET` | `/api/v1/farms` | farmer — own farms, with committed acres |
| `POST` | `/api/v1/farms` | farmer |
| `GET` | `/api/v1/farms/{id}` | owning farmer only (others 404) |
| `PATCH` | `/api/v1/farms/{id}` | owning farmer |
| `GET` | `/api/v1/farms/{id}/cycles` | owning farmer |
| `POST` | `/api/v1/farms/{id}/cycles` | owning farmer |
| `GET` | `/api/v1/crop-cycles` | farmer — all own cycles (`?farm_id=`) |
| `PATCH` | `/api/v1/crop-cycles/{id}` | owning farmer |
| `GET` | `/api/v1/farms/overview` | farmer — farms grouped with their cycles |

Every route reuses ``require_roles(Role.FARMER)`` and scopes by the caller's id: a record
belonging to another farmer answers **404**, never 403, so ids are not confirmed.
Farm mutations and cycle creation lock the **farm row**, so the land-fit check and the
write are one atomic decision.
"""

from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.api.deps import DbSession, require_roles
from app.core.farm import AreaUnit, CropStatus
from app.core.roles import Role
from app.models.farm import Farm
from app.models.user import User
from app.schemas.farm import (
    CyclePage,
    CycleRead,
    CycleUpdate,
    CycleWrite,
    FarmRead,
    FarmUpdate,
    FarmWithCycles,
    FarmWrite,
)
from app.services import farms as farms_service
from app.services.farms import UNSET

router = APIRouter(tags=["farms"])

FarmerUser = Annotated[User, Depends(require_roles(Role.FARMER))]


def _farm_read(db: DbSession, farm: Farm) -> FarmRead:
    used = farms_service.used_area_acres(db, farm.id)
    live = db.query(farms_service.CropCycle).filter(
        farms_service.CropCycle.farm_id == farm.id,
        farms_service.CropCycle.status != CropStatus.HARVESTED.value,
    ).count()
    return FarmRead(
        **FarmRead.model_validate(farm).model_dump(exclude={"used_acres", "live_crop_count"}),
        used_acres=used,
        live_crop_count=live,
    )


# --- farms ------------------------------------------------------------------


@router.get("/farms", response_model=list[FarmRead], summary="Your farms (farmer)")
def list_farms(farmer: FarmerUser, db: DbSession) -> list[FarmRead]:
    return [_farm_read(db, f) for f in farms_service.list_farms(db, farmer)]


@router.get(
    "/farms/overview",
    response_model=list[FarmWithCycles],
    summary="Your farms, each with its crop cycles (farmer)",
)
def farms_overview(farmer: FarmerUser, db: DbSession) -> list[FarmWithCycles]:
    """One request for the whole My Crops screen: farms grouped with their cycles."""
    cycles = farms_service.list_cycles(db, farmer)
    by_farm: dict[int, list] = {}
    for cycle in cycles:
        by_farm.setdefault(cycle.farm_id, []).append(cycle)

    result: list[FarmWithCycles] = []
    for farm in farms_service.list_farms(db, farmer):
        farm_cycles = by_farm.get(farm.id, [])
        live = [c for c in farm_cycles if c.status != CropStatus.HARVESTED.value]
        result.append(
            FarmWithCycles(
                **_farm_read(db, farm).model_dump(),
                cycles=[CycleRead.model_validate(c) for c in farm_cycles],
                live_area_acres=sum((Decimal(c.area_acres) for c in live), start=Decimal("0")),
            )
        )
    return result


@router.post(
    "/farms",
    response_model=FarmRead,
    status_code=status.HTTP_201_CREATED,
    summary="Add a farm (farmer)",
    responses={
        403: {"description": "Account lacks the farmer role"},
        409: {"description": "You already have a farm with that name"},
        422: {"description": "Blank field, non-positive area, or too many decimals"},
    },
)
def create_farm(payload: FarmWrite, farmer: FarmerUser, db: DbSession) -> FarmRead:
    farm = farms_service.create_farm(
        db,
        farmer,
        name=payload.name,
        village=payload.village,
        district=payload.district,
        area=payload.area,
        area_unit=payload.area_unit,
    )
    db.commit()
    db.refresh(farm)
    return _farm_read(db, farm)


@router.get(
    "/farms/{farm_id}",
    response_model=FarmRead,
    summary="One farm (owning farmer only)",
    responses={404: {"description": "Farm not found or not yours"}},
)
def read_farm(farm_id: int, farmer: FarmerUser, db: DbSession) -> FarmRead:
    return _farm_read(db, farms_service.get_farm(db, farm_id, farmer))


@router.patch(
    "/farms/{farm_id}",
    response_model=FarmRead,
    summary="Edit a farm (owning farmer only)",
    responses={
        404: {"description": "Farm not found or not yours"},
        409: {"description": "Name already used, or area below land under live crops"},
        422: {"description": "Invalid area"},
    },
)
def update_farm(
    farm_id: int, payload: FarmUpdate, farmer: FarmerUser, db: DbSession
) -> FarmRead:
    farm = farms_service.lock_farm(db, farm_id, farmer)
    farms_service.update_farm(
        db,
        farm,
        name=payload.name,
        village=payload.village,
        district=payload.district,
        area=payload.area,
        area_unit=payload.area_unit,
    )
    db.commit()
    db.refresh(farm)
    return _farm_read(db, farm)


# --- crop cycles ------------------------------------------------------------


@router.get(
    "/farms/{farm_id}/cycles",
    response_model=CyclePage,
    summary="Crop cycles on one of your farms",
    responses={404: {"description": "Farm not found or not yours"}},
)
def farm_cycles(farm_id: int, farmer: FarmerUser, db: DbSession) -> CyclePage:
    farm = farms_service.get_farm(db, farm_id, farmer)
    items = farms_service.list_cycles(db, farmer, farm_id=farm.id)
    return CyclePage(items=[CycleRead.model_validate(c) for c in items], total=len(items))


@router.post(
    "/farms/{farm_id}/cycles",
    response_model=CycleRead,
    status_code=status.HTTP_201_CREATED,
    summary="Add a crop cycle under your farm",
    responses={
        404: {"description": "Farm not found or not yours"},
        409: {"description": "The cycle's area does not fit the farm's free land"},
        422: {"description": "Invalid dates, crop, or a harvested cycle without a harvest date"},
    },
)
def create_cycle(
    farm_id: int, payload: CycleWrite, farmer: FarmerUser, db: DbSession
) -> CycleRead:
    farm = farms_service.lock_farm(db, farm_id, farmer)
    cycle = farms_service.create_cycle(
        db,
        farmer,
        farm,
        crop=payload.crop,
        variety=payload.variety,
        sowing_date=payload.sowing_date,
        expected_harvest_date=payload.expected_harvest_date,
        status_value=payload.status,
        actual_harvest_date=payload.actual_harvest_date,
        area=payload.area,
    )
    db.commit()
    db.refresh(cycle)
    return CycleRead.model_validate(cycle)


@router.get("/crop-cycles", response_model=CyclePage, summary="All your crop cycles (farmer)")
def list_cycles(
    farmer: FarmerUser,
    db: DbSession,
    farm_id: Annotated[int | None, Query(gt=0)] = None,
) -> CyclePage:
    if farm_id is not None:
        farms_service.get_farm(db, farm_id, farmer)  # 404 if not yours
    items = farms_service.list_cycles(db, farmer, farm_id=farm_id)
    return CyclePage(items=[CycleRead.model_validate(c) for c in items], total=len(items))


@router.patch(
    "/crop-cycles/{cycle_id}",
    response_model=CycleRead,
    summary="Edit a cycle or mark it harvested (owning farmer only)",
    responses={
        404: {"description": "Cycle not found or not yours"},
        409: {"description": "Backwards status change"},
        422: {"description": "Invalid dates or missing harvest date"},
    },
)
def update_cycle(
    cycle_id: int, payload: CycleUpdate, farmer: FarmerUser, db: DbSession
) -> CycleRead:
    cycle = farms_service.get_cycle(db, cycle_id, farmer)
    # Lock the parent farm: status/area decisions are farm-level facts.
    farms_service.lock_farm(db, cycle.farm_id, farmer)
    db.refresh(cycle)
    farms_service.update_cycle(
        db,
        cycle,
        expected_harvest_date=(
            payload.expected_harvest_date
            if "expected_harvest_date" in payload.model_fields_set
            else UNSET
        ),
        status_value=payload.status,
        actual_harvest_date=(
            payload.actual_harvest_date
            if "actual_harvest_date" in payload.model_fields_set
            else UNSET
        ),
        crop=payload.crop,
        variety=payload.variety,
    )
    db.commit()
    db.refresh(cycle)
    return CycleRead.model_validate(cycle)
