"""Operator-led service quotes — drone spraying (Equipment).

| Method | Path | Who |
| --- | --- | --- |
| `POST` | `/equipment-services` | farmer — request a service (machine, acres, date) |
| `GET`  | `/equipment-services/mine` | farmer — own requests |
| `GET`  | `/equipment-services/owner` | equipment owner — requests on own machines |
| `GET`  | `/equipment-services/{id}` | requester or owning operator |
| `POST` | `/equipment-services/{id}/quote` | owning operator — fixed price |
| `POST` | `/equipment-services/{id}/accept` | requester — creates one confirmed booking |
| `POST` | `/equipment-services/{id}/decline` | requester |
| `POST` | `/equipment-services/{id}/cancel` | either party, before acceptance |

A **decision recorded here:** drones are operator-led services, so they are quoted per job
rather than self-rented by the hour/day. Direct rental of a drone is refused on
``POST /equipment-rentals`` with a 409 pointing here.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response, status

from app.api.deps import CurrentUser, DbSession, require_roles
from app.core.roles import Role
from app.models.user import User
from app.schemas.equipment import (
    ServiceQuotePage,
    ServiceQuoteRead,
    ServiceQuoteSubmit,
    ServiceRequestCreate,
)
from app.services import equipment_service as service

router = APIRouter(tags=["equipment"])

FarmerUser = Annotated[User, Depends(require_roles(Role.FARMER))]
OwnerUser = Annotated[User, Depends(require_roles(Role.EQUIPMENT_OWNER))]


@router.post(
    "/equipment-services",
    response_model=ServiceQuoteRead,
    status_code=status.HTTP_201_CREATED,
    summary="Request an operator-led service such as drone spraying (farmer)",
    responses={
        404: {"description": "Equipment not found or paused"},
        409: {"description": "You cannot request your own service"},
        422: {"description": "Not an operator-led service, invalid date, or invalid acres"},
    },
)
def request_service(
    payload: ServiceRequestCreate, farmer: FarmerUser, db: DbSession
) -> ServiceQuoteRead:
    quote = service.request_service(
        db,
        farmer,
        equipment_id=payload.equipment_id,
        acres=payload.acres,
        requested_date=payload.requested_date,
        notes=payload.notes,
    )
    db.commit()
    db.refresh(quote)
    return ServiceQuoteRead.model_validate(quote)


@router.get(
    "/equipment-services/mine",
    response_model=ServiceQuotePage,
    summary="Your own service requests (farmer)",
)
def my_services(farmer: FarmerUser, db: DbSession) -> ServiceQuotePage:
    items = service.list_for_requester(db, farmer)
    return ServiceQuotePage(
        items=[ServiceQuoteRead.model_validate(q) for q in items], total=len(items)
    )


@router.get(
    "/equipment-services/owner",
    response_model=ServiceQuotePage,
    summary="Service requests on your machines (equipment owner)",
)
def owner_services(owner: OwnerUser, db: DbSession) -> ServiceQuotePage:
    items = service.list_for_owner(db, owner)
    return ServiceQuotePage(
        items=[ServiceQuoteRead.model_validate(q) for q in items], total=len(items)
    )


@router.get(
    "/equipment-services/{quote_id}",
    response_model=ServiceQuoteRead,
    summary="One service request (requester or owning operator)",
    responses={404: {"description": "Not found, or not visible to the caller"}},
)
def read_service(quote_id: int, current_user: CurrentUser, db: DbSession) -> ServiceQuoteRead:
    quote = service.get_quote(db, quote_id)
    if current_user.id not in (quote.requester_id, quote.owner_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Service request not found")
    return ServiceQuoteRead.model_validate(quote)


@router.post(
    "/equipment-services/{quote_id}/quote",
    response_model=ServiceQuoteRead,
    summary="Quote a fixed price for a service request (owning operator); idempotent",
    responses={
        200: {"description": "Identical retry — the existing quote is unchanged"},
        404: {"description": "Not found, or not on your machine"},
        409: {"description": "Already accepted, declined or cancelled"},
        422: {"description": "Amount not positive"},
    },
)
def submit_quote(
    quote_id: int, payload: ServiceQuoteSubmit, owner: OwnerUser, db: DbSession
) -> ServiceQuoteRead:
    quote, _changed = service.submit_quote(
        db, owner, quote_id=quote_id, amount=payload.amount, note=payload.note
    )
    db.commit()
    db.refresh(quote)
    return ServiceQuoteRead.model_validate(quote)


@router.post(
    "/equipment-services/{quote_id}/accept",
    response_model=ServiceQuoteRead,
    status_code=status.HTTP_201_CREATED,
    summary="Accept a service quote, creating one confirmed booking (the requester)",
    responses={
        200: {"description": "Already accepted — the original booking is retained"},
        404: {"description": "Not found, or not yours"},
        409: {"description": "Not quoted, machine paused, or that date is taken"},
    },
)
def accept_quote(
    quote_id: int, farmer: FarmerUser, db: DbSession, response: Response
) -> ServiceQuoteRead:
    already = service.get_quote(db, quote_id)
    was_accepted = already.status == "accepted"
    quote, _rental = service.decide(db, farmer, quote_id=quote_id, accept=True)
    db.commit()
    db.refresh(quote)
    if was_accepted:
        response.status_code = status.HTTP_200_OK
    return ServiceQuoteRead.model_validate(quote)


@router.post(
    "/equipment-services/{quote_id}/decline",
    response_model=ServiceQuoteRead,
    summary="Decline a service quote (the requester)",
    responses={404: {"description": "Not found, or not yours"}, 409: {"description": "Not quoted"}},
)
def decline_quote(quote_id: int, farmer: FarmerUser, db: DbSession) -> ServiceQuoteRead:
    quote, _ = service.decide(db, farmer, quote_id=quote_id, accept=False)
    db.commit()
    db.refresh(quote)
    return ServiceQuoteRead.model_validate(quote)


@router.post(
    "/equipment-services/{quote_id}/cancel",
    response_model=ServiceQuoteRead,
    summary="Cancel a service request before it is accepted (either party)",
    responses={
        404: {"description": "Not found, or not visible to the caller"},
        409: {"description": "Already accepted or cancelled"},
    },
)
def cancel_request(quote_id: int, current_user: CurrentUser, db: DbSession) -> ServiceQuoteRead:
    quote = service.cancel_request(db, current_user, quote_id=quote_id)
    db.commit()
    db.refresh(quote)
    return ServiceQuoteRead.model_validate(quote)
