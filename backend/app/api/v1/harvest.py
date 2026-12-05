"""Harvest lots (Phase 15).

| Method | Path | Who |
| --- | --- | --- |
| `GET` | `/api/v1/harvest-lots` | farmer — own lots (`?cycle_id=`) |
| `POST` | `/api/v1/harvest-lots` | farmer — record a harvest on **their own** crop cycle |
| `GET` | `/api/v1/harvest-lots/{id}` | owning farmer only (others 404) |
| `GET` | `/api/v1/harvest-lots/summary` | farmer — total kg available to list |
| `GET` | `/api/v1/crop-cycles/{id}/lots` | owning farmer — lots of one cycle |

Quantity is entered in kg or quintals and stored in kg. ``available_kg`` on a lot is what
is still free to list (``quantity_kg - allocated_kg``). Every route reuses the farmer role
check and scopes by ``farmer_id``: another farmer's lot is a 404, never a 403.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from app.api.deps import DbSession, require_roles
from app.core.roles import Role
from app.models.harvest import HarvestLot
from app.models.user import User
from app.schemas.harvest import HarvestLotCreate, HarvestLotPage, HarvestLotRead
from app.services import harvest as service
from app.services.farms import get_cycle

router = APIRouter(tags=["harvest"])

FarmerUser = Annotated[User, Depends(require_roles(Role.FARMER))]


def _to_read(db: DbSession, lot: HarvestLot) -> HarvestLotRead:
    farm_name, variety = service.farm_and_cycle(db, lot)
    data = HarvestLotRead.model_validate(lot)
    data.farm_name = farm_name
    data.variety = variety
    return data


@router.get(
    "/harvest-lots",
    response_model=HarvestLotPage,
    summary="Your harvest lots (farmer)",
    responses={
        403: {"description": "Account lacks the farmer role"},
        404: {"description": "The crop cycle filter is not yours"},
    },
)
def list_lots(
    farmer: FarmerUser,
    db: DbSession,
    cycle_id: Annotated[int | None, Query(gt=0)] = None,
) -> HarvestLotPage:
    if cycle_id is not None:
        get_cycle(db, cycle_id, farmer)  # 404 if not yours
    items = service.list_lots(db, farmer, cycle_id=cycle_id)
    return HarvestLotPage(items=[_to_read(db, lot) for lot in items], total=len(items))


@router.get(
    "/harvest-lots/summary",
    summary="Total kg available to list across all your harvest lots (farmer)",
)
def summary(farmer: FarmerUser, db: DbSession) -> dict[str, str]:
    available = service.lot_available_today(db, farmer)
    return {"available_kg": format(available, "f")}


@router.post(
    "/harvest-lots",
    response_model=HarvestLotRead,
    status_code=status.HTTP_201_CREATED,
    summary="Record a harvest on your crop cycle",
    responses={
        403: {"description": "Account lacks the farmer role"},
        404: {"description": "Crop cycle not found or not yours"},
        422: {"description": "Non-positive quantity, too many decimals, or a future date"},
    },
)
def create_lot(payload: HarvestLotCreate, farmer: FarmerUser, db: DbSession) -> HarvestLotRead:
    lot = service.create_lot(
        db,
        farmer,
        cycle_id=payload.cycle_id,
        grade=payload.grade.value,
        quantity=payload.quantity,
        unit=payload.unit,
        harvest_date=payload.harvest_date,
        notes=payload.notes,
    )
    db.commit()
    db.refresh(lot)
    return _to_read(db, lot)


@router.get(
    "/harvest-lots/{lot_id}",
    response_model=HarvestLotRead,
    summary="One harvest lot (owning farmer only)",
    responses={404: {"description": "Harvest lot not found or not yours"}},
)
def read_lot(lot_id: int, farmer: FarmerUser, db: DbSession) -> HarvestLotRead:
    return _to_read(db, service.get_lot(db, lot_id, farmer))


@router.get(
    "/crop-cycles/{cycle_id}/lots",
    response_model=HarvestLotPage,
    summary="Harvest lots recorded on one of your crop cycles",
    responses={404: {"description": "Crop cycle not found or not yours"}},
)
def cycle_lots(cycle_id: int, farmer: FarmerUser, db: DbSession) -> HarvestLotPage:
    cycle = get_cycle(db, cycle_id, farmer)
    items = service.list_lots(db, farmer, cycle_id=cycle.id)
    return HarvestLotPage(items=[_to_read(db, lot) for lot in items], total=len(items))
