"""Saved suppliers for buyers and retailers (Phase 34).

| `POST`   | `/api/v1/saved-suppliers`                  | buyer or retailer — save a farmer (idempotent) |
| `GET`    | `/api/v1/saved-suppliers`                  | buyer or retailer — own list |
| `DELETE` | `/api/v1/saved-suppliers/{supplier_id}`    | buyer or retailer — remove (idempotent) |

Only buyers and retailers may keep this list — the same ``require_any_role`` gate the
marketplace uses. Each account sees only its own rows; another account's list is never
visible. The farmer's name and active-listing count come from the marketplace's own
visibility rule (``CropListing.status == 'active'``).
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Response, status

from app.api.deps import DbSession, require_any_role
from app.core.roles import Role
from app.models.user import User
from app.schemas.supplier import (
    SavedSupplierCreate,
    SavedSupplierDeleteResult,
    SavedSupplierRead,
)
from app.services import suppliers as service

router = APIRouter(prefix="/saved-suppliers", tags=["suppliers"])

BuyerOrRetailer = Annotated[
    User, Depends(require_any_role(Role.BUYER, Role.RETAILER))
]


@router.post(
    "",
    response_model=SavedSupplierRead,
    status_code=status.HTTP_201_CREATED,
    summary="Save a farmer as a supplier (buyer or retailer)",
    responses={
        200: {"description": "Already saved — the existing record is returned"},
        403: {"description": "Account is not a buyer or retailer"},
        404: {"description": "No such account"},
        422: {"description": "Target is not a farmer, or is yourself"},
    },
)
def save_supplier(
    payload: SavedSupplierCreate,
    owner: BuyerOrRetailer,
    db: DbSession,
    response: Response,
) -> SavedSupplierRead:
    saved, created = service.save_supplier(db, owner, supplier_id=payload.supplier_id)
    db.commit()

    farmer = service.farmer_or_error(db, saved.supplier_id)
    if not created:
        response.status_code = status.HTTP_200_OK
    return SavedSupplierRead(
        farmer_id=farmer.id,
        farmer_name=farmer.name,
        active_listing_count=service.active_listing_count(db, farmer.id),
        saved_at=saved.created_at,
    )


@router.get(
    "",
    response_model=list[SavedSupplierRead],
    summary="Your saved suppliers, newest first (buyer or retailer)",
    responses={403: {"description": "Account is not a buyer or retailer"}},
)
def list_suppliers(
    owner: BuyerOrRetailer, db: DbSession
) -> list[SavedSupplierRead]:
    return [
        SavedSupplierRead(
            farmer_id=row.farmer_id,
            farmer_name=row.farmer_name,
            active_listing_count=row.active_listing_count,
            saved_at=row.saved_at,
        )
        for row in service.list_suppliers(db, owner)
    ]


@router.delete(
    "/{supplier_id}",
    response_model=SavedSupplierDeleteResult,
    summary="Remove a saved supplier (buyer or retailer); safe to repeat",
    responses={403: {"description": "Account is not a buyer or retailer"}},
)
def remove_supplier(
    supplier_id: int, owner: BuyerOrRetailer, db: DbSession
) -> SavedSupplierDeleteResult:
    removed = service.remove_supplier(db, owner, supplier_id=supplier_id)
    db.commit()
    return SavedSupplierDeleteResult(supplier_id=supplier_id, removed=removed)
