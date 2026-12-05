"""Farmer offer services (Phase 20).

An offer is a **proposal**, not an order: nothing here reserves stock or touches
``available_kg``. Acceptance is a later feature and will reserve through the order workflow.

Validation on send
------------------
Against the **request** (the buyer's bounds):

* it must be live — open and not past its required-by day in India;
* quantity ≤ the requested quantity, and ≤ what is **still needed** (requested minus
  confirmed/completed fulfilment) — the same remainder acceptance enforces;
* price ≤ the buyer's posted maximum.

Against the **listing** (the farmer's actual stock):

* it must be one of the caller's own, active, and for the same crop as the request;
* quantity ≤ the listing's **current** ``available_kg`` — so a listing that has since sold
  down cannot be offered past what is left.

One pending offer per farmer per request. An identical resubmission is treated as a
**retry** and returns the existing offer (200) instead of creating a second one; a
*different* proposal while one is pending is a 409 telling the farmer to withdraw first.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

from fastapi import HTTPException, status
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.activity import india_today
from app.core.offer import OFFER_STATUSES
from app.core.offer import CounterStatus, OfferStatus
from app.core.order_status import OrderStatus
from app.core.payments import money
from app.core.purchase import MAX_PRICE_PER_KG, MAX_QUANTITY_KG, RequestStatus
from app.core.units import QuantityUnit, to_kg
from app.models.crop_listing import CropListing
from app.models.offer import OfferCounter, PurchaseOffer
from app.models.purchase import PurchaseRequest
from app.models.user import User


def _not_found(what: str = "Offer") -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, detail=f"{what} not found")


def _unprocessable(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=detail)


def _conflict(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, detail=detail)


def request_is_live(req: PurchaseRequest, *, today: date | None = None) -> bool:
    day = today or india_today()
    return req.status == RequestStatus.OPEN.value and req.required_by >= day


# --- remaining requirement (Phase 21) -------------------------------------- #


def _fulfilled_kg(db: Session, request_id: int) -> Decimal:
    """Kg already committed to this request by orders that still hold it.

    Confirmed and completed orders count: their goods are promised. A cancelled order does
    not — cancellation releases the stock — so a cancelled fulfilment makes the quantity
    available again, which is exactly the “restore exactly once” rule.
    """
    from app.models.order import Order

    total = db.scalar(
        select(func.coalesce(func.sum(Order.quantity_kg), 0)).where(
            Order.request_id == request_id,
            Order.status.in_((OrderStatus.CONFIRMED.value, OrderStatus.COMPLETED.value)),
        )
    )
    return Decimal(total or 0)


def remaining_kg(db: Session, req: PurchaseRequest) -> Decimal:
    """How much the buyer still needs: requested minus confirmed/completed fulfilment."""
    remaining = Decimal(req.quantity_kg) - _fulfilled_kg(db, req.id)
    return max(Decimal("0"), remaining).quantize(Decimal("0.001"))


# --- reads ------------------------------------------------------------------


def get_request_or_404(db: Session, request_id: int) -> PurchaseRequest:
    req = db.get(PurchaseRequest, request_id)
    if req is None:
        raise _not_found("Request")
    return req


def offers_for_request(db: Session, request_id: int) -> list[PurchaseOffer]:
    return list(
        db.scalars(
            select(PurchaseOffer)
            .where(PurchaseOffer.request_id == request_id)
            .order_by(PurchaseOffer.created_at.desc(), PurchaseOffer.id.desc())
        ).all()
    )


def pending_offer(db: Session, request_id: int, farmer_id: int) -> PurchaseOffer | None:
    return db.scalars(
        select(PurchaseOffer).where(
            PurchaseOffer.request_id == request_id,
            PurchaseOffer.farmer_id == farmer_id,
            PurchaseOffer.status == OfferStatus.PENDING.value,
        )
    ).first()


def list_own(db: Session, farmer: User) -> list[PurchaseOffer]:
    return list(
        db.scalars(
            select(PurchaseOffer)
            .where(PurchaseOffer.farmer_id == farmer.id)
            .order_by(PurchaseOffer.created_at.desc(), PurchaseOffer.id.desc())
        ).all()
    )


def get_offer(db: Session, offer_id: int) -> PurchaseOffer:
    offer = db.get(PurchaseOffer, offer_id)
    if offer is None:
        raise _not_found()
    return offer


def enrichment(db: Session, offers: list[PurchaseOffer]) -> dict[int, dict]:
    """Listing, request and farmer details for a set of offers, in three queries."""
    if not offers:
        return {}
    listing_ids = {o.listing_id for o in offers}
    request_ids = {o.request_id for o in offers}
    farmer_ids = {o.farmer_id for o in offers}
    listings = {
        l.id: l
        for l in db.scalars(select(CropListing).where(CropListing.id.in_(listing_ids))).all()
    }
    requests = {
        r.id: r
        for r in db.scalars(select(PurchaseRequest).where(PurchaseRequest.id.in_(request_ids))).all()
    }
    farmers = {
        uid: name
        for uid, name in db.execute(select(User.id, User.name).where(User.id.in_(farmer_ids))).all()
    }
    # A revised offer written by an agreed counter remembers which counter produced it.
    from app.models.offer import OfferCounter

    countered_from = {
        oid: cid
        for oid, cid in db.execute(
            select(OfferCounter.agreed_offer_id, OfferCounter.id).where(
                OfferCounter.agreed_offer_id.in_({o.id for o in offers})
            )
        ).all()
    }
    out: dict[int, dict] = {}
    for offer in offers:
        listing = listings.get(offer.listing_id)
        req = requests.get(offer.request_id)
        out[offer.id] = {
            "crop": listing.crop if listing else None,
            "grade": listing.grade if listing else None,
            "pickup_date": listing.pickup_date.isoformat() if listing else None,
            "request_quantity_kg": Decimal(req.quantity_kg) if req else None,
            "request_max_price_per_kg": Decimal(req.max_price_per_kg) if req else None,
            "farmer_name": farmers.get(offer.farmer_id),
            "countered_from": countered_from.get(offer.id),
        }
    return out


# --- writes -----------------------------------------------------------------


def _validate_price(price: Decimal) -> None:
    if price <= 0:
        raise _unprocessable("price_per_kg must be greater than zero")
    if price > MAX_PRICE_PER_KG:
        raise _unprocessable(f"price_per_kg exceeds maximum of {MAX_PRICE_PER_KG}")
    if price.as_tuple().exponent < -2:  # type: ignore[operator]
        raise _unprocessable("price_per_kg supports at most 2 decimal places")


def _validate_against_request(req: PurchaseRequest, quantity_kg: Decimal, price: Decimal) -> None:
    if quantity_kg <= 0:
        raise _unprocessable("quantity must be greater than zero")
    if quantity_kg > MAX_QUANTITY_KG:
        raise _unprocessable(f"quantity exceeds maximum of {MAX_QUANTITY_KG} kg")
    if (quantity_kg * 1000) % 1 != 0:
        raise _unprocessable("quantity supports at most 3 decimal places (grams)")
    if quantity_kg > Decimal(req.quantity_kg):
        raise _unprocessable(
            f"You can offer at most {req.quantity_kg} kg — the quantity the buyer asked for"
        )
    # The price rules are shared with a counter-offer, which is price-only.
    _validate_price(price)
    if price > Decimal(req.max_price_per_kg):
        raise _unprocessable(
            f"Your price is above the buyer's maximum of {req.max_price_per_kg} INR per kg"
        )


def _validate_listing(
    db: Session, farmer: User, listing_id: int, *, crop: str, quantity_kg: Decimal
) -> CropListing:
    listing = db.get(CropListing, listing_id)
    if listing is None or listing.farmer_id != farmer.id:
        # Another farmer's listing is a 404, so its id is never confirmed.
        raise _not_found("Listing")
    if listing.status != "active":
        raise _conflict("That listing is closed, so it cannot be offered from")
    if listing.crop != crop:
        raise _unprocessable(f"That listing is for {listing.crop}, but the request is for {crop}")
    if quantity_kg > Decimal(listing.available_kg):
        raise _unprocessable(
            f"That listing has only {listing.available_kg} kg available right now"
        )
    return listing


def send_offer(
    db: Session,
    farmer: User,
    *,
    request_id: int,
    listing_id: int,
    quantity: Decimal,
    unit: QuantityUnit,
    price_per_kg: Decimal,
    message: str | None,
) -> tuple[PurchaseOffer, bool]:
    """Send (or idempotently resend) an offer. Returns ``(offer, created)``."""
    req = get_request_or_404(db, request_id)
    if not request_is_live(req):
        raise _conflict("This request is closed or past its required-by date; no new offers")

    quantity_kg = to_kg(quantity, unit)
    _validate_against_request(req, quantity_kg, price_per_kg)
    listing = _validate_listing(
        db, farmer, listing_id, crop=req.crop, quantity_kg=quantity_kg
    )

    existing = pending_offer(db, request_id, farmer.id)
    if existing is not None:
        # Identical resubmission is a retry: return the stored offer unchanged.
        if (
            existing.listing_id == listing.id
            and Decimal(existing.quantity_kg) == quantity_kg
            and Decimal(existing.price_per_kg) == money(price_per_kg)
            and (existing.message or None) == (message or None)
        ):
            return existing, False
        raise _conflict(
            "You already have a pending offer on this request. Withdraw it before sending "
            "a different one."
        )

    # A *new* offer may not exceed what the buyer still needs. This reuses the same
    # remaining calculation acceptance uses, so an offer that would be refused on accept is
    # refused here instead. It sits after the retry check above on purpose: an identical
    # resubmission is still returned unchanged, even if fulfilment has since shrunk the
    # remainder below its quantity.
    left = remaining_kg(db, req)
    if quantity_kg > left:
        raise _conflict(
            f"Only {left} kg of this request is still needed; the offer is {quantity_kg} kg"
        )

    offer = PurchaseOffer(
        request_id=req.id,
        farmer_id=farmer.id,
        listing_id=listing.id,
        district=listing.district,
        quantity_kg=quantity_kg,
        price_per_kg=money(price_per_kg),
        status=OfferStatus.PENDING.value,
        message=message,
    )
    db.add(offer)
    db.flush()
    return offer, True


_LIVE_OFFER = (OfferStatus.PENDING.value, OfferStatus.COUNTERED.value)


def withdraw(db: Session, farmer: User, offer: PurchaseOffer) -> PurchaseOffer:
    if offer.farmer_id != farmer.id:
        raise _not_found()
    if offer.status not in _LIVE_OFFER:
        raise _conflict(f"This offer is already {offer.status} and cannot be withdrawn")
    # Withdrawing closes an open counter too: the offer it ran against is gone.
    for counter in open_counters(db, offer.id):
        counter.status = CounterStatus.WITHDRAWN.value
        counter.decided_at = datetime.now(UTC)
        counter.decided_by = farmer.id
        db.flush()
    offer.status = OfferStatus.WITHDRAWN.value
    offer.decided_at = datetime.now(UTC)
    offer.decided_by = farmer.id
    db.flush()
    return offer


def decline(db: Session, buyer: User, offer: PurchaseOffer) -> PurchaseOffer:
    if offer.status != OfferStatus.PENDING.value:
        if offer.status == OfferStatus.COUNTERED.value:
            raise _conflict(
                "A counter-offer is waiting for the farmer; withdraw it before declining "
                "the offer"
            )
        raise _conflict(f"This offer is already {offer.status} and cannot be declined")
    offer.status = OfferStatus.DECLINED.value
    offer.decided_at = datetime.now(UTC)
    offer.decided_by = buyer.id
    db.flush()
    return offer


# --- buyer counter-offers (Phase 23) ---------------------------------------
#
# A counter-offer is **price-only** on an existing pending offer: same quantity, a revised
# INR/kg inside the request's current budget. It is a negotiation around the proposal, not a
# new proposal, so it never reserves stock. The original offer keeps its own price in the
# history; agreeing writes a *new* pending offer at the proposed rate and supersedes the
# original.
#
# Ordering: the request row is locked first, then the offer row, the same order acceptance
# uses. So a counter and an acceptance cannot interleave — whichever runs second sees the
# first one's committed state.


def _lock_request(db: Session, request_id: int) -> PurchaseRequest | None:
    return db.scalars(
        select(PurchaseRequest)
        .where(PurchaseRequest.id == request_id)
        .with_for_update()
    ).first()


def _lock_offer(db: Session, offer_id: int) -> PurchaseOffer | None:
    return db.scalars(
        select(PurchaseOffer).where(PurchaseOffer.id == offer_id).with_for_update()
    ).first()


def open_counters(db: Session, offer_id: int) -> list[OfferCounter]:
    """The counters on this offer still waiting for the farmer (normally zero or one)."""
    return list(
        db.scalars(
            select(OfferCounter).where(
                OfferCounter.offer_id == offer_id,
                OfferCounter.status == CounterStatus.OPEN.value,
            )
        ).all()
    )


def open_counter(db: Session, offer_id: int) -> OfferCounter | None:
    counters = open_counters(db, offer_id)
    return counters[0] if counters else None


def counters_for_request(db: Session, request_id: int) -> list[OfferCounter]:
    """All counters on a request, oldest first — the negotiation history."""
    return list(
        db.scalars(
            select(OfferCounter)
            .where(OfferCounter.request_id == request_id)
            .order_by(OfferCounter.created_at.asc(), OfferCounter.id.asc())
        ).all()
    )


def counter_enrichment(db: Session, counters: list[OfferCounter]) -> dict[int, dict]:
    """Offer-side details for a set of counters, in one query."""
    if not counters:
        return {}
    offers = {
        o.id: o
        for o in db.scalars(
            select(PurchaseOffer).where(PurchaseOffer.id.in_({c.offer_id for c in counters}))
        ).all()
    }
    # Crop and district live on the listing the offer came from, as in ``enrichment``.
    listings = {
        l.id: l
        for l in db.scalars(
            select(CropListing).where(
                CropListing.id.in_({o.listing_id for o in offers.values()})
            )
        ).all()
    }
    requests = {
        r.id: r
        for r in db.scalars(
            select(PurchaseRequest).where(
                PurchaseRequest.id.in_({c.request_id for c in counters})
            )
        ).all()
    }
    farmers = {
        uid: name
        for uid, name in db.execute(
            select(User.id, User.name).where(User.id.in_({c.farmer_id for c in counters}))
        ).all()
    }
    out: dict[int, dict] = {}
    for counter in counters:
        offer = offers.get(counter.offer_id)
        listing = listings.get(offer.listing_id) if offer else None
        req = requests.get(counter.request_id)
        out[counter.id] = {
            "crop": listing.crop if listing else None,
            "district": listing.district if listing else None,
            "farmer_name": farmers.get(counter.farmer_id),
            "request_max_price_per_kg": Decimal(req.max_price_per_kg) if req else None,
        }
    return out


def propose_counter(
    db: Session,
    buyer: User,
    *,
    offer_id: int,
    proposed_price_per_kg: Decimal,
    message: str | None,
) -> tuple[OfferCounter, bool]:
    """Buyer proposes a revised price for a pending farmer offer.

    Returns ``(counter, created)``. An identical re-submission is a **retry**: it returns the
    open counter unchanged (200) instead of opening a second one. A *different* price while
    one is open is a 409 telling the buyer to withdraw the open counter first.
    """
    db.flush()
    offer = db.get(PurchaseOffer, offer_id)
    if offer is None:
        raise _not_found()
    req = get_request_or_404(db, offer.request_id)

    # Lock order: request, then offer (the order acceptance uses).
    req = _lock_request(db, req.id) or req
    offer = _lock_offer(db, offer.id) or offer
    if req.requester_id != buyer.id:
        # Another buyer's request: 404, so the id is never confirmed.
        raise _not_found("Request")
    if req.status != RequestStatus.OPEN.value:
        raise _conflict("This request is closed; its offers can no longer be countered")
    if offer.status not in _LIVE_OFFER:
        raise _conflict(f"This offer is already {offer.status} and cannot be countered")

    _validate_price(proposed_price_per_kg)
    if Decimal(proposed_price_per_kg) > Decimal(req.max_price_per_kg):
        raise _unprocessable(
            f"Your price is above the request's maximum of {req.max_price_per_kg} INR per kg"
        )
    proposed = money(proposed_price_per_kg)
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
            "You already have an open counter-offer on this offer. Withdraw it before "
            "proposing a different price."
        )

    counter = OfferCounter(
        offer_id=offer.id,
        request_id=req.id,
        buyer_id=buyer.id,
        farmer_id=offer.farmer_id,
        original_price_per_kg=Decimal(offer.price_per_kg),
        proposed_price_per_kg=proposed,
        quantity_kg=Decimal(offer.quantity_kg),
        message=message,
        status=CounterStatus.OPEN.value,
    )
    db.add(counter)
    # The offer is parked: not acceptable while the farmer decides.
    offer.status = OfferStatus.COUNTERED.value
    db.flush()
    return counter, True


def respond_to_counter(
    db: Session, farmer: User, *, counter_id: int, agree: bool
) -> tuple[OfferCounter, PurchaseOffer]:
    """The farmer agrees to or declines an open counter. Returns ``(counter, new_offer)``.

    **Agree** writes a new **pending** offer at the proposed rate (same listing, quantity and
    crop, so the original proposal's terms survive) and marks the original ``superseded``.
    Stock is untouched — an offer is a proposal; only acceptance reserves it.

    **Decline** closes the counter and returns the original offer to ``pending``, so the buyer
    may accept it again under the usual checks.
    """
    db.flush()
    counter = db.get(OfferCounter, counter_id)
    if counter is None:
        raise _not_found("Counter-offer")

    req = _lock_request(db, counter.request_id)
    if req is None:  # pragma: no cover - FK guarantees it exists
        raise _not_found("Request")
    offer = _lock_offer(db, counter.offer_id)
    if offer is None:  # pragma: no cover - FK keeps them paired
        raise _not_found()
    if counter.farmer_id != farmer.id:
        # Not the farmer who was countered: 404, never 403.
        raise _not_found("Counter-offer")

    db.refresh(counter)
    if counter.status != CounterStatus.OPEN.value:
        raise _conflict(f"This counter-offer is already {counter.status}")
    if offer.status not in _LIVE_OFFER:
        raise _conflict(
            f"The offer this counter-offer was made on is already {offer.status}"
        )
    if not request_is_live(req):
        raise _conflict("This request is closed or past its required-by date")

    now = datetime.now(UTC)
    counter.decided_at = now
    counter.decided_by = farmer.id

    if not agree:
        counter.status = CounterStatus.DECLINED.value
        # Back to a plain proposal, acceptable again under the usual checks.
        offer.status = OfferStatus.PENDING.value
        db.flush()
        return counter, offer

    agreed = PurchaseOffer(
        request_id=offer.request_id,
        farmer_id=offer.farmer_id,
        listing_id=offer.listing_id,
        district=offer.district,
        quantity_kg=Decimal(counter.quantity_kg),
        price_per_kg=Decimal(counter.proposed_price_per_kg),
        status=OfferStatus.PENDING.value,
        message=counter.message,
    )
    db.add(agreed)
    db.flush()

    counter.status = CounterStatus.AGREED.value
    counter.agreed_offer_id = agreed.id
    offer.status = OfferStatus.SUPERSEDED.value
    offer.decided_at = now
    offer.decided_by = farmer.id
    db.flush()
    return counter, agreed


def withdraw_counter(db: Session, buyer: User, counter_id: int) -> OfferCounter:
    """The buyer takes back an open counter; the original offer becomes pending again."""
    db.flush()
    counter = db.get(OfferCounter, counter_id)
    if counter is None:
        raise _not_found("Counter-offer")
    req = _lock_request(db, counter.request_id)
    if req is None:  # pragma: no cover
        raise _not_found("Request")
    if counter.buyer_id != buyer.id:
        raise _not_found("Counter-offer")
    db.refresh(counter)
    if counter.status != CounterStatus.OPEN.value:
        raise _conflict(f"This counter-offer is already {counter.status}")

    offer = _lock_offer(db, counter.offer_id)
    counter.status = CounterStatus.WITHDRAWN.value
    counter.decided_at = datetime.now(UTC)
    counter.decided_by = buyer.id
    if offer is not None and offer.status == OfferStatus.COUNTERED.value:
        offer.status = OfferStatus.PENDING.value
    db.flush()
    return counter


# --- acceptance -> confirmed order (Phase 21) ------------------------------- #


def order_for_offer(db: Session, offer_id: int):
    """The order an accepted offer produced, if any (used for idempotent retries)."""
    from app.models.order import Order

    return db.scalars(select(Order).where(Order.offer_id == offer_id)).first()


def accept_offer(db: Session, buyer: User, offer: PurchaseOffer):
    """Accept a pending offer and create a **confirmed** crop order, atomically.

    Everything that decides the outcome happens in one transaction, under one lock order:
    **request row → listing row**, matching the order in which other flows take them, so a
    concurrent accept and a concurrent cancel cannot deadlock.

    Checks, in order:

    1. the request belongs to this buyer and is still **open**;
    2. the offer is still **pending**;
    3. the listing has enough **available** stock;
    4. the offer still fits what is **left** of the request; and
    5. the offer's price is still within the buyer's **current** maximum.

    Stock is then reserved exactly as a normal farmer confirmation reserves it (one
    conditional ``UPDATE``), and the order history records ``requested -> confirmed``. The
    order stores ``offer_id``, which is unique, so a retried acceptance returns the same
    order instead of reserving twice.
    """
    from app.models.order import Order
    from app.services import orders as orders_service

    existing = order_for_offer(db, offer.id)
    if existing is not None:
        # Idempotent retry: the work is already done.
        return existing, False

    req = db.scalars(
        select(PurchaseRequest).where(PurchaseRequest.id == offer.request_id).with_for_update()
    ).first()
    if req is None or req.requester_id != buyer.id:
        # Not this buyer's request: 404, never 403, so the id is not confirmed.
        raise _not_found("Request")
    if req.status != RequestStatus.OPEN.value:
        raise _conflict("This request is closed; its offers can no longer be accepted")

    # Re-read the offer under the request lock: it may have changed while we waited.
    db.refresh(offer)
    if offer.status == OfferStatus.COUNTERED.value:
        # The buyer has proposed a different price; answer the counter instead.
        raise _conflict(
            "A counter-offer is open on this offer. Resolve it before accepting."
        )
    if offer.status != OfferStatus.PENDING.value:
        raise _conflict(f"This offer is already {offer.status}")

    listing = db.scalars(
        select(CropListing).where(CropListing.id == offer.listing_id).with_for_update()
    ).first()
    if listing is None:  # pragma: no cover - FK guarantees it exists
        raise _not_found("Listing")
    if listing.status != "active":
        raise _conflict("The listing for this offer is closed, so it cannot be accepted")

    quantity = Decimal(offer.quantity_kg)
    price = Decimal(offer.price_per_kg)

    if quantity > Decimal(listing.available_kg):
        raise _conflict(
            f"Insufficient stock: {listing.available_kg} kg available, {quantity} kg offered"
        )

    left = remaining_kg(db, req)
    if quantity > left:
        raise _conflict(
            f"Only {left} kg of this request is still needed; the offer is {quantity} kg"
        )

    if price > Decimal(req.max_price_per_kg):
        raise _conflict(
            f"The offer price is above the request's current maximum of "
            f"{req.max_price_per_kg} INR per kg"
        )

    # Reserve stock exactly once, exactly as a farmer confirmation does.
    reserved = db.execute(
        update(CropListing)
        .where(
            CropListing.id == listing.id,
            CropListing.available_kg >= quantity,
        )
        .values(available_kg=CropListing.available_kg - quantity)
        .returning(CropListing.available_kg)
    ).first()
    if reserved is None:  # pragma: no cover - guarded by the check above
        raise _conflict("Insufficient stock")

    now = datetime.now(UTC)
    order = Order(
        listing_id=listing.id,
        farmer_id=listing.farmer_id,
        buyer_id=buyer.id,
        crop=listing.crop,
        grade=listing.grade,
        district=listing.district,
        quantity_kg=quantity,
        # The agreed price is the offer's, not the listing's current price.
        price_per_kg=price,
        total_amount=orders_service.money(quantity * price),
        status=OrderStatus.CONFIRMED.value,
        confirmed_at=now,
        offer_id=offer.id,
        request_id=req.id,
    )
    db.add(order)
    db.flush()

    # Reuse the normal order history: a confirmed order has both transitions recorded.
    orders_service.record_order_status(
        db, order, from_status=None, to_status=OrderStatus.REQUESTED.value,
        actor=buyer, actor_role="buyer",
    )
    orders_service.record_order_status(
        db, order, from_status=OrderStatus.REQUESTED.value, to_status=OrderStatus.CONFIRMED.value,
        actor=buyer, actor_role="buyer",
    )

    offer.status = OfferStatus.ACCEPTED.value
    offer.decided_at = now
    offer.decided_by = buyer.id
    db.flush()
    return order, True


__all__ = [
    "OFFER_STATUSES",
    "decline",
    "enrichment",
    "get_offer",
    "get_request_or_404",
    "list_own",
    "offers_for_request",
    "pending_offer",
    "request_is_live",
    "send_offer",
    "withdraw",
]
