"""Saved addresses for any signed-in account (Phase 33).

| `POST`   | `/api/v1/addresses`              | any account — create |
| `GET`    | `/api/v1/addresses`              | any account — own list |
| `GET`    | `/api/v1/addresses/{address_id}` | owner only |
| `PATCH`  | `/api/v1/addresses/{address_id}` | owner only — edit |
| `DELETE` | `/api/v1/addresses/{address_id}` | owner only — delete |

Open to **all eight public account roles** (any authenticated account), because every role
may have a pickup or delivery address. Ownership is enforced here: another account's
address is a 404, never a 403.
"""

from fastapi import APIRouter, HTTPException, status

from app.api.deps import CurrentUser, DbSession
from app.schemas.address import (
    SavedAddressCreate,
    SavedAddressRead,
    SavedAddressUpdate,
)
from app.services import addresses as service

router = APIRouter(prefix="/addresses", tags=["addresses"])


@router.post(
    "",
    response_model=SavedAddressRead,
    status_code=status.HTTP_201_CREATED,
    summary="Save an address (any signed-in account)",
    responses={422: {"description": "Invalid PIN code, district, or missing field"}},
)
def create_address(
    payload: SavedAddressCreate, current_user: CurrentUser, db: DbSession
) -> SavedAddressRead:
    row = service.create_address(
        db,
        current_user,
        label=payload.label,
        address=payload.address,
        village_or_city=payload.village_or_city,
        district=payload.district,
        pin_code=payload.pin_code,
        contact_number=payload.contact_number,
    )
    db.commit()
    db.refresh(row)
    return row


@router.get(
    "",
    response_model=list[SavedAddressRead],
    summary="Your saved addresses, newest first",
)
def list_addresses(current_user: CurrentUser, db: DbSession) -> list[SavedAddressRead]:
    return [SavedAddressRead.model_validate(a) for a in service.list_addresses(db, current_user)]


@router.get(
    "/{address_id}",
    response_model=SavedAddressRead,
    summary="One of your saved addresses",
    responses={404: {"description": "Address not found, or not yours"}},
)
def read_address(
    address_id: int, current_user: CurrentUser, db: DbSession
) -> SavedAddressRead:
    return service.owned_address(db, address_id, current_user)


@router.patch(
    "/{address_id}",
    response_model=SavedAddressRead,
    summary="Edit one of your saved addresses",
    responses={404: {"description": "Address not found, or not yours"}},
)
def update_address(
    address_id: int, payload: SavedAddressUpdate, current_user: CurrentUser, db: DbSession
) -> SavedAddressRead:
    row = service.owned_address(db, address_id, current_user)
    updated = service.update_address(
        db,
        row,
        label=payload.label,
        address_text=payload.address,
        village_or_city=payload.village_or_city,
        district=payload.district,
        pin_code=payload.pin_code,
        contact_number=payload.contact_number,
        contact_provided="contact_number" in payload.model_fields_set,
    )
    db.commit()
    db.refresh(updated)
    return updated


@router.delete(
    "/{address_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete one of your saved addresses",
    responses={404: {"description": "Address not found, or not yours"}},
)
def delete_address(address_id: int, current_user: CurrentUser, db: DbSession) -> None:
    row = service.owned_address(db, address_id, current_user)
    service.delete_address(db, row)
    db.commit()
    return None
