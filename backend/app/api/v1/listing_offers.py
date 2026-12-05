"""Buyer offers on crop listings (Sell My Crops).

This is the mirror image of :mod:`app.api.v1.offers`: there the buyer posts a request and
farmers offer; here the farmer lists and **buyers** offer.

| Method | Path | Who |
| --- | --- | --- |
| `POST` | `/listings/{id}/offers` | buyer/retailer — offer on a listing |
| `GET`  | `/listings/{id}/offers` | owning farmer (all), or the offering buyer (their own) |
| `GET`  | `/listing-offers/mine` | buyer/retailer — their own offers |
| `GET`  | `/listing-offers/received` | farmer — offers on their listings (sell history) |
| `POST` | `/listing-offers/{id}/withdraw` | the offering buyer |
| `POST` | `/listing-offers/{id}/decline` | owning farmer |
| `POST` | `/listing-offers/{id}/accept` | owning farmer — creates one confirmed order + reserves stock |
| `POST` | `/listing-offers/{id}/counter` | owning farmer — propose a revised price |
| `GET`  | `/listing-offers/{id}/counters` | offering buyer, or owning farmer |
| `POST` | `/listing-offers/counters/{id}/agree` | the countered buyer — new pending offer |
| `POST` | `/listing-offers/counters/{id}/decline` | the countered buyer — original pending again |
| `POST` | `/listing-offers/counters/{id}/withdraw` | owning farmer — take the counter back |

An offer is a proposal: no stock moves until the farmer accepts. Anything the caller may not
see is a **404**, never a 403, so ids are not confirmed to strangers.
"""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response, status

from app.api.deps import CurrentUser, DbSession, require_any_role, require_roles
from app.core.roles import Role
from app.models.user import User
from app.schemas.listing_offer import (
    ListingCounterCreate,
    ListingCounterPage,
    ListingCounterRead,
    ListingCounterResponded,
    ListingOfferAccepted,
    ListingOfferCreate,
    ListingOfferPage,
    ListingOfferRead,
)
from app.services import listing_offer as service

router = APIRouter(tags=["listing-offers"])

FarmerUser = Annotated[User, Depends(require_roles(Role.FARMER))]
BuyerUser = Annotated[User, Depends(require_any_role(Role.BUYER, Role.RETAILER))]


def _to_read(db: DbSession, offer, extra: dict | None = None) -> ListingOfferRead:
    data = ListingOfferRead.model_validate(offer)
    info = extra if extra is not None else service.enrichment(db, [offer]).get(offer.id, {})
    for field in ("crop", "grade", "district", "listing_price_per_kg", "buyer_name"):
        setattr(data, field, info.get(field))
    # ``pickup_date`` is enriched as an ISO string; parse it back into a date so the
    # response model serialises the same calendar day without a type warning.
    raw_pickup = info.get("pickup_date")
    data.pickup_date = date.fromisoformat(raw_pickup) if raw_pickup else None
    return data


def _page(db: DbSession, offers: list) -> ListingOfferPage:
    extra = service.enrichment(db, offers)
    return ListingOfferPage(
        items=[_to_read(db, o, extra.get(o.id)) for o in offers], total=len(offers)
    )


# --- buyer: send, list, withdraw --------------------------------------------


@router.post(
    "/listings/{listing_id}/offers",
    response_model=ListingOfferRead,
    status_code=status.HTTP_201_CREATED,
    summary="Offer to buy from a listing (buyers and retailers)",
    responses={
        200: {"description": "Identical retry — the existing open offer is returned"},
        403: {"description": "Account lacks a buyer or retailer role"},
        404: {"description": "Listing not found"},
        409: {"description": "Listing closed, own listing, or a different offer is already open"},
        422: {"description": "Invalid quantity or price"},
    },
)
def send_offer(
    listing_id: int,
    payload: ListingOfferCreate,
    buyer: BuyerUser,
    db: DbSession,
    response: Response,
) -> ListingOfferRead:
    offer, created = service.send_offer(
        db,
        buyer,
        listing_id=listing_id,
        quantity=payload.quantity,
        unit=payload.unit,
        price_per_kg=payload.price_per_kg,
        message=payload.message,
    )
    db.commit()
    db.refresh(offer)
    if not created:
        response.status_code = status.HTTP_200_OK
    return _to_read(db, offer)


@router.get(
    "/listing-offers/mine",
    response_model=ListingOfferPage,
    summary="Your own offers on listings, past ones included (buyer/retailer)",
    responses={403: {"description": "Account lacks a buyer or retailer role"}},
)
def my_offers(buyer: BuyerUser, db: DbSession) -> ListingOfferPage:
    return _page(db, service.offers_for_buyer(db, buyer))


@router.get(
    "/listing-offers/received",
    response_model=ListingOfferPage,
    summary="Offers on your listings — the selling history (farmer)",
    responses={403: {"description": "Account lacks the farmer role"}},
)
def received_offers(farmer: FarmerUser, db: DbSession) -> ListingOfferPage:
    return _page(db, service.offers_for_farmer(db, farmer))


@router.get(
    "/listings/{listing_id}/offers",
    response_model=ListingOfferPage,
    summary="Offers on one listing (owning farmer, or the offering buyer)",
    responses={404: {"description": "Listing not found, or not visible to the caller"}},
)
def listing_offers(
    listing_id: int, current_user: CurrentUser, db: DbSession
) -> ListingOfferPage:
    listing = service.get_listing_or_404(db, listing_id)
    if listing.farmer_id == current_user.id:
        offers = service.offers_for_listing(db, listing.id)
    elif listing.status == "active" and (
        current_user.has_role(Role.BUYER) or current_user.has_role(Role.RETAILER)
    ):
        offers = [
            o for o in service.offers_for_listing(db, listing.id) if o.buyer_id == current_user.id
        ]
    else:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Listing not found")
    return _page(db, offers)


@router.post(
    "/listing-offers/{offer_id}/withdraw",
    response_model=ListingOfferRead,
    summary="Withdraw your own open offer (buyer)",
    responses={
        404: {"description": "Offer not found, or not yours"},
        409: {"description": "Offer is no longer open"},
    },
)
def withdraw_offer(offer_id: int, buyer: BuyerUser, db: DbSession) -> ListingOfferRead:
    offer = service.withdraw_offer(db, buyer, offer_id)
    db.commit()
    db.refresh(offer)
    return _to_read(db, offer)


# --- farmer: decline, accept -------------------------------------------------


@router.post(
    "/listing-offers/{offer_id}/decline",
    response_model=ListingOfferRead,
    summary="Decline an offer on your listing (owning farmer)",
    responses={
        404: {"description": "Offer not found, or not on your listing"},
        409: {"description": "Offer is no longer open"},
    },
)
def decline_offer(offer_id: int, farmer: FarmerUser, db: DbSession) -> ListingOfferRead:
    offer = service.decline_offer(db, farmer, offer_id)
    db.commit()
    db.refresh(offer)
    return _to_read(db, offer)


@router.post(
    "/listing-offers/{offer_id}/accept",
    response_model=ListingOfferAccepted,
    status_code=status.HTTP_201_CREATED,
    summary="Accept a buyer's offer, create one confirmed order, reserve stock (farmer)",
    responses={
        200: {"description": "Retry — the order created by the first acceptance"},
        404: {"description": "Offer not found, or not on your listing"},
        409: {
            "description": (
                "Offer not pending (countered/decided), listing closed, or insufficient stock"
            )
        },
    },
)
def accept_offer(
    offer_id: int, farmer: FarmerUser, db: DbSession, response: Response
) -> ListingOfferAccepted:
    order, created = service.accept_offer(db, farmer, offer_id)
    db.commit()
    db.refresh(order)
    offer = service.get_offer(db, offer_id)
    db.refresh(offer)
    if not created:
        response.status_code = status.HTTP_200_OK
    return ListingOfferAccepted(
        offer=_to_read(db, offer), order_id=order.id, order_status=order.status
    )


# --- farmer counter-offers ---------------------------------------------------


def _counter_read(counter) -> ListingCounterRead:
    return ListingCounterRead.model_validate(counter)


@router.post(
    "/listing-offers/{offer_id}/counter",
    response_model=ListingCounterRead,
    status_code=status.HTTP_201_CREATED,
    summary="Propose a revised price on a buyer's open offer (owning farmer)",
    responses={
        200: {"description": "Identical retry — the open counter is returned unchanged"},
        404: {"description": "Offer not found, or not on your listing"},
        409: {"description": "Offer not open, or a different counter is already open"},
        422: {"description": "Not a different price, or badly formed"},
    },
)
def counter_offer(
    offer_id: int,
    payload: ListingCounterCreate,
    farmer: FarmerUser,
    db: DbSession,
    response: Response,
) -> ListingCounterRead:
    counter, created = service.counter_offer(
        db,
        farmer,
        offer_id=offer_id,
        proposed_price_per_kg=payload.price_per_kg,
        message=payload.message,
    )
    db.commit()
    db.refresh(counter)
    if not created:
        response.status_code = status.HTTP_200_OK
    return _counter_read(counter)


@router.get(
    "/listing-offers/{offer_id}/counters",
    response_model=ListingCounterPage,
    summary="Counter-offers on one offer, oldest first (offering buyer or owning farmer)",
    responses={404: {"description": "Offer not found, or not visible to the caller"}},
)
def offer_counters(
    offer_id: int, current_user: CurrentUser, db: DbSession
) -> ListingCounterPage:
    offer = service.get_offer(db, offer_id)
    if current_user.id not in (offer.buyer_id, offer.farmer_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Offer not found")
    items = service.counters_for_offer(db, offer.id)
    return ListingCounterPage(
        items=[_counter_read(c) for c in items], total=len(items)
    )


@router.post(
    "/listing-offers/counters/{counter_id}/agree",
    response_model=ListingCounterResponded,
    status_code=status.HTTP_201_CREATED,
    summary="Agree to the farmer's counter (the countered buyer) — new pending offer",
    responses={
        404: {"description": "Counter-offer not found, or not meant for you"},
        409: {"description": "Counter already answered, original offer gone"},
    },
)
def agree_counter(counter_id: int, buyer: BuyerUser, db: DbSession) -> ListingCounterResponded:
    counter, offer = service.respond_to_counter(db, buyer, counter_id=counter_id, agree=True)
    db.commit()
    db.refresh(counter)
    db.refresh(offer)
    return ListingCounterResponded(counter=_counter_read(counter), offer=_to_read(db, offer))


@router.post(
    "/listing-offers/counters/{counter_id}/decline",
    response_model=ListingCounterResponded,
    summary="Decline the farmer's counter (the countered buyer) — original offer live again",
    responses={
        404: {"description": "Counter-offer not found, or not meant for you"},
        409: {"description": "Counter already answered"},
    },
)
def decline_counter(counter_id: int, buyer: BuyerUser, db: DbSession) -> ListingCounterResponded:
    counter, offer = service.respond_to_counter(db, buyer, counter_id=counter_id, agree=False)
    db.commit()
    db.refresh(counter)
    db.refresh(offer)
    return ListingCounterResponded(counter=_counter_read(counter), offer=_to_read(db, offer))


@router.post(
    "/listing-offers/counters/{counter_id}/withdraw",
    response_model=ListingCounterRead,
    summary="Withdraw your own open counter (owning farmer)",
    responses={
        404: {"description": "Counter-offer not found, or not yours"},
        409: {"description": "Counter already answered"},
    },
)
def withdraw_counter(counter_id: int, farmer: FarmerUser, db: DbSession) -> ListingCounterRead:
    counter = service.withdraw_counter(db, farmer, counter_id)
    db.commit()
    db.refresh(counter)
    return _counter_read(counter)
