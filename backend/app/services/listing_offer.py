"""Buyer offers on crop listings, their counters, and acceptance into an order.

Roles are the mirror of :mod:`app.services.offer`:

* the **buyer** (or retailer) sends an offer on a farmer's listing;
* the **farmer** withdraws/declines/counters — here the farmer owns the thing being sold;
* accepting an offer creates **exactly one confirmed order** and reserves stock in the same
  transaction, using the unique ``orders.offer_id`` constraint as the last line of defence.

Lock ordering is the same as every other stock-moving flow: **listing row → offer row**, then
re-read under the lock. That is what lets an accept and a concurrent second accept (or a
withdraw) serialise instead of double-reserving.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from fastapi import HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.listing_offer import (
    ListingCounterStatus,
    ListingOfferStatus,
)
from app.core.offer import OfferStatus
from app.core.order_status import OrderStatus
from app.core.payments import money
from app.core.purchase import MAX_PRICE_PER_KG, MAX_QUANTITY_KG
from app.core.units import QuantityUnit, to_kg
from app.models.crop_listing import CropListing
from app.models.listing_offer import ListingOffer, ListingOfferCounter
from app.models.user import User

# Statuses that still occupy the buyer's one-open-offer slot on a listing.
_LIVE_OFFER = (ListingOfferStatus.PENDING.value, ListingOfferStatus.COUNTERED.value)


def _not_found(what: str = "Offer") -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, detail=f"{what} not found")


def _conflict(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, detail=detail)


def _unprocessable(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=detail)


def _validate_price(price: Decimal) -> None:
    if price <= 0:
        raise _unprocessable("price_per_kg must be greater than zero")
    if price > MAX_PRICE_PER_KG:
        raise _unprocessable(f"price_per_kg exceeds maximum of {MAX_PRICE_PER_KG}")
    if price.as_tuple().exponent < -2:
        raise _unprocessable("price_per_kg supports at most 2 decimal places")


def _validate_quantity(quantity_kg: Decimal) -> None:
    if quantity_kg <= 0:
        raise _unprocessable("quantity must be greater than zero")
    if quantity_kg > MAX_QUANTITY_KG:
        raise _unprocessable(f"quantity exceeds maximum of {MAX_QUANTITY_KG} kg")
    if (quantity_kg * 1000) % 1 != 0:
        raise _unprocessable("quantity supports at most 3 decimal places (grams)")


# --- reads ------------------------------------------------------------------


def get_listing_or_404(db: Session, listing_id: int) -> CropListing:
    listing = db.get(CropListing, listing_id)
    if listing is None:
        raise _not_found("Listing")
    return listing


def get_offer(db: Session, offer_id: int) -> ListingOffer:
    offer = db.get(ListingOffer, offer_id)
    if offer is None:
        raise _not_found()
    return offer


def offers_for_listing(db: Session, listing_id: int) -> list[ListingOffer]:
    return list(
        db.scalars(
            select(ListingOffer)
            .where(ListingOffer.listing_id == listing_id)
            .order_by(ListingOffer.created_at.desc(), ListingOffer.id.desc())
        ).all()
    )


def offers_for_farmer(db: Session, farmer: User) -> list[ListingOffer]:
    """Every offer against the farmer's own listings, newest first — the sell history view."""
    return list(
        db.scalars(
            select(ListingOffer)
            .where(ListingOffer.farmer_id == farmer.id)
            .order_by(ListingOffer.created_at.desc(), ListingOffer.id.desc())
        ).all()
    )


def offers_for_buyer(db: Session, buyer: User) -> list[ListingOffer]:
    return list(
        db.scalars(
            select(ListingOffer)
            .where(ListingOffer.buyer_id == buyer.id)
            .order_by(ListingOffer.created_at.desc(), ListingOffer.id.desc())
        ).all()
    )


def pending_offer(db: Session, listing_id: int, buyer_id: int) -> ListingOffer | None:
    return db.scalars(
        select(ListingOffer).where(
            ListingOffer.listing_id == listing_id,
            ListingOffer.buyer_id == buyer_id,
            ListingOffer.status.in_(_LIVE_OFFER),
        )
    ).first()


def counters_for_offer(db: Session, offer_id: int) -> list[ListingOfferCounter]:
    return list(
        db.scalars(
            select(ListingOfferCounter)
            .where(ListingOfferCounter.offer_id == offer_id)
            .order_by(ListingOfferCounter.created_at.asc(), ListingOfferCounter.id.asc())
        ).all()
    )


def open_counter(db: Session, offer_id: int) -> ListingOfferCounter | None:
    return db.scalars(
        select(ListingOfferCounter).where(
            ListingOfferCounter.offer_id == offer_id,
            ListingOfferCounter.status == ListingCounterStatus.OPEN.value,
        )
    ).first()


def get_counter(db: Session, counter_id: int) -> ListingOfferCounter:
    counter = db.get(ListingOfferCounter, counter_id)
    if counter is None:
        raise _not_found("Counter-offer")
    return counter


def enrichment(db: Session, offers: list[ListingOffer]) -> dict[int, dict]:
    """Listing and counterparty details for a set of offers, in two queries."""
    if not offers:
        return {}
    listings = {
        l.id: l
        for l in db.scalars(
            select(CropListing).where(CropListing.id.in_({o.listing_id for o in offers}))
        ).all()
    }
    buyer_ids = {o.buyer_id for o in offers}
    names = {
        uid: name
        for uid, name in db.execute(
            select(User.id, User.name).where(User.id.in_(buyer_ids))
        ).all()
    }
    out: dict[int, dict] = {}
    for offer in offers:
        listing = listings.get(offer.listing_id)
        out[offer.id] = {
            "crop": listing.crop if listing else None,
            "grade": listing.grade if listing else None,
            "district": listing.district if listing else None,
            "pickup_date": listing.pickup_date.isoformat() if listing else None,
            "listing_price_per_kg": Decimal(listing.price_per_kg) if listing else None,
            "buyer_name": names.get(offer.buyer_id),
        }
    return out


# --- writes -----------------------------------------------------------------


def _lock_listing(db: Session, listing_id: int) -> CropListing:
    listing = db.scalars(
        select(CropListing).where(CropListing.id == listing_id).with_for_update()
    ).first()
    if listing is None:
        raise _not_found("Listing")
    return listing


def _lock_offer(db: Session, offer_id: int) -> ListingOffer:
    offer = db.scalars(
        select(ListingOffer).where(ListingOffer.id == offer_id).with_for_update()
    ).first()
    if offer is None:
        raise _not_found()
    return offer


def send_offer(
    db: Session,
    buyer: User,
    *,
    listing_id: int,
    quantity: Decimal,
    unit: QuantityUnit,
    price_per_kg: Decimal,
    message: str | None,
) -> tuple[ListingOffer, bool]:
    """Send (or idempotently resend) a buyer's offer on a listing. ``(offer, created)``."""
    listing = get_listing_or_404(db, listing_id)
    if listing.status != "active":
        raise _conflict("This listing is closed, so it cannot take offers")
    if listing.farmer_id == buyer.id:
        raise _conflict("You cannot make an offer on your own listing")

    quantity_kg = to_kg(quantity, unit)
    _validate_quantity(quantity_kg)
    _validate_price(price_per_kg)

    existing = pending_offer(db, listing.id, buyer.id)
    if existing is not None:
        if (
            Decimal(existing.quantity_kg) == quantity_kg
            and Decimal(existing.price_per_kg) == money(price_per_kg)
            and (existing.message or None) == (message or None)
        ):
            return existing, False
        raise _conflict(
            "You already have an open offer on this listing. Withdraw it before sending a "
            "different one."
        )

    offer = ListingOffer(
        listing_id=listing.id,
        buyer_id=buyer.id,
        farmer_id=listing.farmer_id,
        quantity_kg=quantity_kg,
        price_per_kg=money(price_per_kg),
        status=ListingOfferStatus.PENDING.value,
        message=message,
    )
    db.add(offer)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        won = pending_offer(db, listing.id, buyer.id)
        if won is None:  # pragma: no cover - only reachable on a lost insert
            raise
        return won, False
    return offer, True


def withdraw_offer(db: Session, buyer: User, offer_id: int) -> ListingOffer:
    offer = _lock_offer(db, offer_id)
    if offer.buyer_id != buyer.id:
        raise _not_found()
    if offer.status not in _LIVE_OFFER:
        raise _conflict(f"This offer is already {offer.status} and cannot be withdrawn")
    for counter in counters_for_offer(db, offer.id):
        if counter.status == ListingCounterStatus.OPEN.value:
            counter.status = ListingCounterStatus.WITHDRAWN.value
            counter.decided_at = datetime.now(UTC)
            counter.decided_by = buyer.id
    offer.status = ListingOfferStatus.WITHDRAWN.value
    offer.decided_at = datetime.now(UTC)
    offer.decided_by = buyer.id
    db.flush()
    return offer


def decline_offer(db: Session, farmer: User, offer_id: int) -> ListingOffer:
    offer = _lock_offer(db, offer_id)
    if offer.farmer_id != farmer.id:
        raise _not_found()
    if offer.status == ListingOfferStatus.COUNTERED.value:
        raise _conflict(
            "A counter-offer is open on this offer; wait for the buyer or withdraw the counter"
        )
    if offer.status != ListingOfferStatus.PENDING.value:
        raise _conflict(f"This offer is already {offer.status} and cannot be declined")
    offer.status = ListingOfferStatus.DECLINED.value
    offer.decided_at = datetime.now(UTC)
    offer.decided_by = farmer.id
    db.flush()
    return offer


def counter_offer(
    db: Session,
    farmer: User,
    *,
    offer_id: int,
    proposed_price_per_kg: Decimal,
    message: str | None,
) -> tuple[ListingOfferCounter, bool]:
    """Farmer proposes a price-only counter. ``(counter, created)``; identical is a retry."""
    offer = _lock_offer(db, offer_id)
    if offer.farmer_id != farmer.id:
        raise _not_found()

    _validate_price(proposed_price_per_kg)
    proposed = money(proposed_price_per_kg)
    if offer.status not in _LIVE_OFFER:
        raise _conflict(f"This offer is already {offer.status} and cannot be countered")
    if proposed == Decimal(offer.price_per_kg):
        raise _unprocessable("A counter-offer must be a different price from the offer")

    existing = open_counter(db, offer.id)
    if existing is not None:
        if (
            Decimal(existing.proposed_price_per_kg) == proposed
            and (existing.message or None) == (message or None)
        ):
            return existing, False
        raise _conflict(
            "You already have an open counter-offer here. Withdraw it before proposing a "
            "different price."
        )

    counter = ListingOfferCounter(
        offer_id=offer.id,
        listing_id=offer.listing_id,
        farmer_id=farmer.id,
        buyer_id=offer.buyer_id,
        original_price_per_kg=Decimal(offer.price_per_kg),
        proposed_price_per_kg=proposed,
        quantity_kg=Decimal(offer.quantity_kg),
        message=message,
        status=ListingCounterStatus.OPEN.value,
    )
    db.add(counter)
    offer.status = ListingOfferStatus.COUNTERED.value
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        won = open_counter(db, offer_id)
        if won is None:  # pragma: no cover
            raise
        return won, False
    return counter, True


def respond_to_counter(
    db: Session, buyer: User, *, counter_id: int, agree: bool
) -> tuple[ListingOfferCounter, ListingOffer]:
    """The buyer agrees to a farmer's counter (new pending offer) or declines it."""
    counter = _lock_offer_counter(db, counter_id)
    if counter.buyer_id != buyer.id:
        raise _not_found("Counter-offer")
    if counter.status != ListingCounterStatus.OPEN.value:
        raise _conflict(f"This counter-offer is already {counter.status}")

    offer = _lock_offer(db, counter.offer_id)
    if offer.status not in _LIVE_OFFER:
        raise _conflict(f"The offer this counter was made on is already {offer.status}")

    now = datetime.now(UTC)
    counter.decided_at = now
    counter.decided_by = buyer.id

    if not agree:
        counter.status = ListingCounterStatus.DECLINED.value
        offer.status = ListingOfferStatus.PENDING.value
        db.flush()
        return counter, offer

    agreed = ListingOffer(
        listing_id=offer.listing_id,
        buyer_id=offer.buyer_id,
        farmer_id=offer.farmer_id,
        quantity_kg=Decimal(counter.quantity_kg),
        price_per_kg=Decimal(counter.proposed_price_per_kg),
        status=ListingOfferStatus.PENDING.value,
        message=counter.message,
    )
    db.add(agreed)
    db.flush()

    counter.status = ListingCounterStatus.AGREED.value
    counter.agreed_offer_id = agreed.id
    offer.status = ListingOfferStatus.SUPERSEDED.value
    offer.decided_at = now
    offer.decided_by = buyer.id
    db.flush()
    return counter, agreed


def withdraw_counter(db: Session, farmer: User, counter_id: int) -> ListingOfferCounter:
    counter = _lock_offer_counter(db, counter_id)
    if counter.farmer_id != farmer.id:
        raise _not_found("Counter-offer")
    if counter.status != ListingCounterStatus.OPEN.value:
        raise _conflict(f"This counter-offer is already {counter.status}")
    offer = _lock_offer(db, counter.offer_id)
    counter.status = ListingCounterStatus.WITHDRAWN.value
    counter.decided_at = datetime.now(UTC)
    counter.decided_by = farmer.id
    if offer.status == ListingOfferStatus.COUNTERED.value:
        offer.status = ListingOfferStatus.PENDING.value
    db.flush()
    return counter


def _lock_offer_counter(db: Session, counter_id: int) -> ListingOfferCounter:
    counter = db.scalars(
        select(ListingOfferCounter)
        .where(ListingOfferCounter.id == counter_id)
        .with_for_update()
    ).first()
    if counter is None:
        raise _not_found("Counter-offer")
    return counter


def order_for_offer(db: Session, offer_id: int):
    from app.models.order import Order

    return db.scalars(select(Order).where(Order.listing_offer_id == offer_id)).first()


def accept_offer(db: Session, farmer: User, offer_id: int):
    """The **farmer** accepts a buyer's pending offer; creates one confirmed order.

    Stock is reserved with the same conditional ``UPDATE`` a normal confirmation uses, and
    the order carries ``listing_offer_id`` which is unique — so a retried acceptance returns
    the original order rather than reserving twice. Returns ``(order, created)``.
    """
    from app.models.order import Order
    from app.services import orders as orders_service

    existing = order_for_offer(db, offer_id)
    if existing is not None:
        return existing, False

    # Lock order: listing first (the stock that will move), then the offer.
    peek = db.get(ListingOffer, offer_id)
    if peek is None:
        raise _not_found()
    listing = _lock_listing(db, peek.listing_id)
    offer = _lock_offer(db, offer_id)
    if offer.farmer_id != farmer.id:
        # Not this farmer's listing: 404, never 403.
        raise _not_found()
    if offer.status != ListingOfferStatus.PENDING.value:
        if offer.status == ListingOfferStatus.COUNTERED.value:
            raise _conflict(
                "A counter-offer is open on this offer. Resolve it before accepting."
            )
        # A concurrent acceptance may have won the lock first and committed its order
        # just before we re-read. Replay that order (idempotent) instead of 409-ing a retry.
        won = order_for_offer(db, offer_id)
        if offer.status == ListingOfferStatus.ACCEPTED.value and won is not None:
            return won, False
        raise _conflict(f"This offer is already {offer.status}")

    if listing.status != "active":
        raise _conflict("The listing for this offer is closed, so it cannot be accepted")

    quantity = Decimal(offer.quantity_kg)
    price = Decimal(offer.price_per_kg)

    reserved = db.execute(
        update(CropListing)
        .where(CropListing.id == listing.id, CropListing.available_kg >= quantity)
        .values(available_kg=CropListing.available_kg - quantity)
        .returning(CropListing.available_kg)
    ).first()
    if reserved is None:
        raise _conflict(
            f"Insufficient stock: {listing.available_kg} kg available, {quantity} kg offered"
        )

    now = datetime.now(UTC)
    order = Order(
        listing_id=listing.id,
        farmer_id=listing.farmer_id,
        buyer_id=offer.buyer_id,
        crop=listing.crop,
        grade=listing.grade,
        district=listing.district,
        quantity_kg=quantity,
        price_per_kg=price,
        total_amount=orders_service.money(quantity * price),
        status=OrderStatus.CONFIRMED.value,
        confirmed_at=now,
        listing_offer_id=offer.id,
    )
    db.add(order)
    try:
        db.flush()
    except IntegrityError:
        # A concurrent acceptance won the unique ``orders.listing_offer_id`` index. Resolve
        # to the order it created so a retried/racing acceptance never reserves twice.
        db.rollback()
        won = order_for_offer(db, offer_id)
        if won is None:  # pragma: no cover - only reachable on a lost insert
            raise
        return won, False

    orders_service.record_order_status(
        db, order, from_status=None, to_status=OrderStatus.REQUESTED.value,
        actor=farmer, actor_role="buyer",
    )
    orders_service.record_order_status(
        db, order, from_status=OrderStatus.REQUESTED.value, to_status=OrderStatus.CONFIRMED.value,
        actor=farmer, actor_role="farmer",
    )

    offer.status = ListingOfferStatus.ACCEPTED.value
    offer.decided_at = now
    offer.decided_by = farmer.id
    db.flush()
    return order, True


__all__ = [
    "OfferStatus",
    "accept_offer",
    "counter_offer",
    "counters_for_offer",
    "decline_offer",
    "enrichment",
    "get_counter",
    "get_listing_or_404",
    "get_offer",
    "offers_for_buyer",
    "offers_for_farmer",
    "offers_for_listing",
    "open_counter",
    "pending_offer",
    "respond_to_counter",
    "send_offer",
    "withdraw_counter",
    "withdraw_offer",
]
