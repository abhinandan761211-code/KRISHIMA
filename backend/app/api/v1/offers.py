"""Farmer offers on purchase requests (Phase 20).

| Method | Path | Who |
| --- | --- | --- |
| `POST` | `/api/v1/purchase-requests/{id}/offers` | farmer — send an offer from their own listing |
| `GET` | `/api/v1/purchase-requests/{id}/offers` | owner buyer, or the offering farmer |
| `GET` | `/api/v1/offers/mine` | farmer — their own offers, past ones included |
| `POST` | `/api/v1/offers/{id}/withdraw` | offering farmer |
| `POST` | `/api/v1/offers/{id}/decline` | owning buyer |
| `POST` | `/api/v1/offers/{id}/counter` | owning buyer — propose a revised price (Phase 23) |
| `GET` | `/api/v1/offers/{id}/counters` | owner buyer, or the offered farmer |
| `POST` | `/api/v1/counters/{id}/agree` | the countered farmer — new pending offer at the proposed rate |
| `POST` | `/api/v1/counters/{id}/decline` | the countered farmer — original offer pending again |
| `POST` | `/api/v1/counters/{id}/withdraw` | owning buyer — take the counter back |

An offer is a **proposal**: no stock is reserved here. Acceptance (a later feature) will
reserve through the normal order workflow. Ownership is enforced in FastAPI: a request or
offer belonging to another account is a **404**.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response, status

from app.api.deps import CurrentUser, DbSession, require_any_role, require_roles
from app.core.roles import Role
from app.models.offer import PurchaseOffer
from app.models.user import User
from app.schemas.offer import (
    CounterCreate,
    CounterPage,
    CounterRead,
    CounterRespondedResponse,
    OfferCreate,
    OfferPage,
    OfferRead,
    OrderCreatedResponse,
)
from app.schemas.order import OrderRead
from app.services import offer as service

router = APIRouter(tags=["offers"])

FarmerUser = Annotated[User, Depends(require_roles(Role.FARMER))]
BuyerUser = Annotated[User, Depends(require_any_role(Role.BUYER, Role.RETAILER))]


def _to_read(db: DbSession, offer: PurchaseOffer, extra: dict | None = None) -> OfferRead:
    data = OfferRead.model_validate(offer)
    info = extra if extra is not None else service.enrichment(db, [offer]).get(offer.id, {})
    data.crop = info.get("crop")
    data.grade = info.get("grade")
    data.pickup_date = info.get("pickup_date")
    data.request_quantity_kg = info.get("request_quantity_kg")
    data.request_max_price_per_kg = info.get("request_max_price_per_kg")
    data.farmer_name = info.get("farmer_name")
    data.countered_from = info.get("countered_from")
    return data


@router.get(
    "/offers/mine",
    response_model=OfferPage,
    summary="Your own offers, past ones included (farmer)",
    responses={403: {"description": "Account lacks the farmer role"}},
)
def my_offers(farmer: FarmerUser, db: DbSession) -> OfferPage:
    offers = service.list_own(db, farmer)
    extra = service.enrichment(db, offers)
    return OfferPage(
        items=[_to_read(db, o, extra.get(o.id)) for o in offers], total=len(offers)
    )


@router.post(
    "/purchase-requests/{request_id}/offers",
    response_model=OfferRead,
    status_code=status.HTTP_201_CREATED,
    summary="Send an offer from one of your listings (farmer)",
    responses={
        200: {"description": "Identical retry — the existing pending offer is returned"},
        403: {"description": "Account lacks the farmer role"},
        404: {"description": "Request or listing not found, or the listing is not yours"},
        409: {"description": "Request closed/expired, listing closed, or a different offer is already pending"},
        422: {"description": "Quantity exceeds the request or the listing's availability, or the price exceeds the buyer's maximum"},
    },
)
def send_offer(
    request_id: int,
    payload: OfferCreate,
    farmer: FarmerUser,
    db: DbSession,
    response: Response,
) -> OfferRead:
    offer, created = service.send_offer(
        db,
        farmer,
        request_id=request_id,
        listing_id=payload.listing_id,
        quantity=payload.quantity,
        unit=payload.unit,
        price_per_kg=payload.price_per_kg,
        message=payload.message,
    )
    db.commit()
    db.refresh(offer)
    if not created:
        # A retry is not a new resource.
        response.status_code = status.HTTP_200_OK
    return _to_read(db, offer)


@router.get(
    "/purchase-requests/{request_id}/offers",
    response_model=OfferPage,
    summary="Offers on a request (owner buyer, or the offering farmer)",
    responses={404: {"description": "Request not found, or not visible to the caller"}},
)
def request_offers(
    request_id: int,
    current_user: CurrentUser,
    db: DbSession,
) -> OfferPage:
    """The owner sees every offer on their request; a farmer sees only their own.

    A farmer legitimately has no offers on a request yet, so an empty list is a real
    answer for them. Anyone who is *neither* the owner nor a farmer — another buyer, a
    retailer — gets a **404**, so the endpoint never confirms that a request id exists to
    someone it has nothing to do with.
    """
    req = service.get_request_or_404(db, request_id)
    if req.requester_id == current_user.id:
        offers = service.offers_for_request(db, request_id)
    elif current_user.has_role(Role.FARMER):
        if not service.request_is_live(req):
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Request not found")
        offers = [
            o for o in service.offers_for_request(db, request_id)
            if o.farmer_id == current_user.id
        ]
    else:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Request not found")
    extra = service.enrichment(db, offers)
    return OfferPage(items=[_to_read(db, o, extra.get(o.id)) for o in offers], total=len(offers))


@router.post(
    "/offers/{offer_id}/withdraw",
    response_model=OfferRead,
    summary="Withdraw your own pending offer (farmer)",
    responses={
        404: {"description": "Offer not found or not yours"},
        409: {"description": "Offer is no longer pending"},
    },
)
def withdraw_offer(offer_id: int, farmer: FarmerUser, db: DbSession) -> OfferRead:
    offer = service.get_offer(db, offer_id)
    if offer.farmer_id != farmer.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Offer not found")
    service.withdraw(db, farmer, offer)
    db.commit()
    db.refresh(offer)
    return _to_read(db, offer)


@router.post(
    "/offers/{offer_id}/decline",
    response_model=OfferRead,
    summary="Decline an offer on your request (owning buyer)",
    responses={
        404: {"description": "Offer not found, or not on your request"},
        409: {"description": "Offer is no longer pending"},
    },
)
def decline_offer(offer_id: int, buyer: BuyerUser, db: DbSession) -> OfferRead:
    offer = service.get_offer(db, offer_id)
    req = service.get_request_or_404(db, offer.request_id)
    if req.requester_id != buyer.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Offer not found")
    service.decline(db, buyer, offer)
    db.commit()
    db.refresh(offer)
    return _to_read(db, offer)


@router.post(
    "/offers/{offer_id}/accept",
    response_model=OrderCreatedResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Accept a pending offer and create a confirmed order (owning buyer)",
    responses={
        200: {"description": "Retry — the order created by the first acceptance"},
        404: {"description": "Offer not found, or not on your request"},
        409: {"description": "Request closed, offer no longer pending, insufficient stock, over budget, or not enough still needed"},
    },
)
def accept_offer(
    offer_id: int, buyer: BuyerUser, db: DbSession, response: Response
) -> OrderCreatedResponse:
    """Owner only. One transaction: request open, stock available, offer fits what is left
    and the current budget. Stock is reserved and the order is confirmed exactly once."""
    offer = service.get_offer(db, offer_id)
    req = service.get_request_or_404(db, offer.request_id)
    if req.requester_id != buyer.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Offer not found")

    order, created = service.accept_offer(db, buyer, offer)
    db.commit()
    db.refresh(order)
    db.refresh(offer)
    if not created:
        # A retry returns the order the first acceptance made.
        response.status_code = status.HTTP_200_OK
    return OrderCreatedResponse(order=OrderRead.model_validate(order), offer=_to_read(db, offer))


# --- buyer counter-offers (Phase 23) ---------------------------------------
#
# Price-only: the buyer names a new INR/kg for the same quantity, inside the request's
# current budget. The original and proposed rates both stay in history.


def _counter_read(db: DbSession, counter, extra: dict | None = None) -> CounterRead:
    data = CounterRead.model_validate(counter)
    info = extra if extra is not None else service.counter_enrichment(db, [counter]).get(counter.id, {})
    data.farmer_name = info.get("farmer_name")
    data.crop = info.get("crop")
    data.district = info.get("district")
    data.request_max_price_per_kg = info.get("request_max_price_per_kg")
    return data


@router.post(
    "/offers/{offer_id}/counter",
    response_model=CounterRead,
    status_code=status.HTTP_201_CREATED,
    summary="Propose a revised price on a pending offer (owning buyer)",
    responses={
        200: {"description": "Identical retry — the open counter is returned unchanged"},
        403: {"description": "Account lacks the buyer/retailer role"},
        404: {"description": "Offer not found, or not on your request"},
        409: {"description": "Offer no longer pending, request closed, or a different counter is already open"},
        422: {"description": "Price above the request's maximum, not a different price, or badly formed"},
    },
)
def counter_offer(
    offer_id: int,
    payload: CounterCreate,
    buyer: BuyerUser,
    db: DbSession,
    response: Response,
) -> CounterRead:
    """Only the request owner can counter, and only within the current budget. An identical
    resubmission returns the open counter (200); a different price while one is open is a
    409. While a counter is open the original offer cannot be accepted."""
    counter, created = service.propose_counter(
        db,
        buyer,
        offer_id=offer_id,
        proposed_price_per_kg=payload.price_per_kg,
        message=payload.message,
    )
    db.commit()
    db.refresh(counter)
    if not created:
        response.status_code = status.HTTP_200_OK
    return _counter_read(db, counter)


@router.get(
    "/offers/{offer_id}/counters",
    response_model=CounterPage,
    summary="Counter-offers on one offer, oldest first (owner buyer or the offered farmer)",
    responses={404: {"description": "Offer not found, or not visible to the caller"}},
)
def offer_counters(offer_id: int, current_user: CurrentUser, db: DbSession) -> CounterPage:
    offer = service.get_offer(db, offer_id)
    req = service.get_request_or_404(db, offer.request_id)
    if current_user.id not in (req.requester_id, offer.farmer_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Offer not found")
    items = service.counters_for_request(db, req.id)
    items = [c for c in items if c.offer_id == offer.id]
    extra = service.counter_enrichment(db, items)
    return CounterPage(
        items=[_counter_read(db, c, extra.get(c.id)) for c in items], total=len(items)
    )


@router.post(
    "/counters/{counter_id}/agree",
    response_model=CounterRespondedResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Agree to a counter-offer (the countered farmer)",
    responses={
        404: {"description": "Counter-offer not found, or not meant for you"},
        409: {"description": "Counter already answered, original offer gone, or request closed"},
    },
)
def agree_counter(counter_id: int, farmer: FarmerUser, db: DbSession) -> CounterRespondedResponse:
    """Writes a **new pending offer** at the proposed rate and supersedes the original.
    No stock moves: only the buyer accepting the final offer reserves it."""
    counter, offer = service.respond_to_counter(db, farmer, counter_id=counter_id, agree=True)
    db.commit()
    db.refresh(counter)
    db.refresh(offer)
    return CounterRespondedResponse(
        counter=_counter_read(db, counter), offer=_to_read(db, offer)
    )


@router.post(
    "/counters/{counter_id}/decline",
    response_model=CounterRespondedResponse,
    summary="Decline a counter-offer (the countered farmer)",
    responses={
        404: {"description": "Counter-offer not found, or not meant for you"},
        409: {"description": "Counter already answered, or the request closed"},
    },
)
def decline_counter(
    counter_id: int, farmer: FarmerUser, db: DbSession
) -> CounterRespondedResponse:
    """Closes the counter and returns the **original offer to pending**, so the buyer may
    accept it again under the usual checks."""
    counter, offer = service.respond_to_counter(db, farmer, counter_id=counter_id, agree=False)
    db.commit()
    db.refresh(counter)
    db.refresh(offer)
    return CounterRespondedResponse(
        counter=_counter_read(db, counter), offer=_to_read(db, offer)
    )


@router.post(
    "/counters/{counter_id}/withdraw",
    response_model=CounterRead,
    summary="Withdraw your own open counter-offer (owning buyer)",
    responses={
        404: {"description": "Counter-offer not found or not yours"},
        409: {"description": "Counter already answered"},
    },
)
def withdraw_counter(counter_id: int, buyer: BuyerUser, db: DbSession) -> CounterRead:
    counter = service.withdraw_counter(db, buyer, counter_id)
    db.commit()
    db.refresh(counter)
    return _counter_read(db, counter)
