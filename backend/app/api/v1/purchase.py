"""Buyer purchase requests (Phase 19).

| Method | Path | Who |
| --- | --- | --- |
| `POST` | `/api/v1/purchase-requests` | buyer / retailer — post their own request |
| `GET` | `/api/v1/purchase-requests/mine` | buyer / retailer — own history (`?include_closed=`) |
| `GET` | `/api/v1/purchase-requests/{id}` | owner, or any farmer while the request is live |
| `PATCH` | `/api/v1/purchase-requests/{id}` | owning buyer / retailer |
| `POST` | `/api/v1/purchase-requests/{id}/close` | owning buyer / retailer |
| `GET` | `/api/v1/purchase-requests` | farmer — browse open requests (`?crop=`, `?district=`) |

Farmers never see closed requests or ones whose ``required_by`` day has passed **in India**.
The requester always sees their own history, closed and expired included. Ownership is
enforced here in FastAPI: a request belonging to another account is a **404**, never 403.
"""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from app.api.deps import CurrentUser, DbSession, require_any_role, require_roles
from app.core.activity import india_today
from app.core.purchase import RequestStatus
from app.core.roles import Role
from app.models.purchase import PurchaseRequest
from app.models.user import User
from app.schemas.purchase import (
    RequestClosed,
    RequestCreate,
    RequestPage,
    RequestRead,
    RequestUpdate,
)
from app.services import purchase as service

router = APIRouter(tags=["purchase requests"])

RequesterUser = Annotated[User, Depends(require_any_role(Role.BUYER, Role.RETAILER))]
FarmerUser = Annotated[User, Depends(require_roles(Role.FARMER))]


def _to_read(
    req: PurchaseRequest, names: dict[int, str], *, today: date, remaining: object | None = None
) -> RequestRead:
    data = RequestRead.model_validate(req)
    data.expired = req.required_by < today
    data.requester_name = names.get(req.requester_id)
    if remaining is not None:
        data.remaining_kg = remaining
    return data


@router.get(
    "/purchase-requests/mine",
    response_model=RequestPage,
    summary="Your own purchase requests, closed and expired included (buyer/retailer)",
    responses={403: {"description": "Account lacks the buyer or retailer role"}},
)
def my_requests(
    user: RequesterUser,
    db: DbSession,
    include_closed: Annotated[bool, Query(description="Include closed requests")] = True,
    crop: Annotated[str | None, Query()] = None,
    district: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> RequestPage:
    items, total = service.list_mine(
        db, user, include_closed=include_closed, crop=crop, district=district,
        limit=limit, offset=offset,
    )
    today = india_today()
    names = service.requester_names(db, items)
    return RequestPage(
        items=[
            _to_read(r, names, today=today, remaining=service.remaining(db, r)) for r in items
        ],
        total=total, limit=limit, offset=offset,
    )


@router.get(
    "/purchase-requests",
    response_model=RequestPage,
    summary="Browse open purchase requests (farmers)",
    responses={
        403: {"description": "Account lacks the farmer role"},
    },
)
def browse_requests(
    farmer: FarmerUser,
    db: DbSession,
    crop: Annotated[str | None, Query(description="Crop name, e.g. onion")] = None,
    district: Annotated[str | None, Query(description="District, e.g. Nashik")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> RequestPage:
    """Open requests only — closed ones, and ones past their required-by day in India, are
    excluded. This is the Find Buyers list."""
    items, total = service.search_open(
        db, crop=crop, district=district, limit=limit, offset=offset
    )
    today = india_today()
    names = service.requester_names(db, items)
    return RequestPage(
        items=[
            _to_read(r, names, today=today, remaining=service.remaining(db, r)) for r in items
        ],
        total=total, limit=limit, offset=offset,
    )


@router.post(
    "/purchase-requests",
    response_model=RequestRead,
    status_code=status.HTTP_201_CREATED,
    summary="Post a purchase request (buyers and retailers)",
    responses={
        403: {"description": "Account lacks the buyer or retailer role"},
        422: {"description": "Unknown crop/district, non-positive quantity, or a required_by date that is not in the future"},
    },
)
def create_request(payload: RequestCreate, user: RequesterUser, db: DbSession) -> RequestRead:
    req = service.create(
        db,
        user,
        crop=payload.crop,
        quantity=payload.quantity,
        unit=payload.unit,
        district=payload.district,
        max_price_per_kg=payload.max_price_per_kg,
        required_by=payload.required_by,
        notes=payload.notes,
    )
    db.commit()
    db.refresh(req)
    return _to_read(
        req,
        service.requester_names(db, [req]),
        today=india_today(),
        remaining=service.remaining(db, req),
    )


@router.get(
    "/purchase-requests/{request_id}",
    response_model=RequestRead,
    summary="Read one request (owner, or any farmer while it is live)",
    responses={404: {"description": "Request not found, closed, expired, or not visible to the caller"}},
)
def read_request(request_id: int, current_user: CurrentUser, db: DbSession) -> RequestRead:
    req = service.get_visible(db, request_id, current_user)
    return _to_read(
        req,
        service.requester_names(db, [req]),
        today=india_today(),
        remaining=service.remaining(db, req),
    )


@router.patch(
    "/purchase-requests/{request_id}",
    response_model=RequestRead,
    summary="Edit your own purchase request (buyer/retailer)",
    responses={
        403: {"description": "Account lacks the buyer or retailer role"},
        404: {"description": "Request not found or not yours"},
        409: {"description": "Request is closed"},
    },
)
def update_request(
    request_id: int, payload: RequestUpdate, user: RequesterUser, db: DbSession
) -> RequestRead:
    req = service.get_owned(db, request_id, user)
    service.update(
        db,
        req,
        crop=payload.crop,
        quantity=payload.quantity,
        unit=payload.unit,
        district=payload.district,
        max_price_per_kg=payload.max_price_per_kg,
        required_by=payload.required_by,
        notes=payload.notes,
        notes_set="notes" in payload.model_fields_set,
    )
    db.commit()
    db.refresh(req)
    return _to_read(
        req,
        service.requester_names(db, [req]),
        today=india_today(),
        remaining=service.remaining(db, req),
    )


@router.post(
    "/purchase-requests/{request_id}/close",
    response_model=RequestClosed,
    summary="Close your own purchase request (buyer/retailer)",
    responses={
        404: {"description": "Request not found or not yours"},
        409: {"description": "Request is already closed"},
    },
)
def close_request(request_id: int, user: RequesterUser, db: DbSession) -> RequestClosed:
    req = service.get_owned(db, request_id, user)
    service.close(db, req)
    db.commit()
    db.refresh(req)
    return RequestClosed(
        id=req.id,
        status=RequestStatus(req.status),
        closed_at=req.closed_at,
    )
