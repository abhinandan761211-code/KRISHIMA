"""Purchase request services (Phase 19).

Ownership follows the project convention: a request the caller may not touch is a **404**,
never 403, so another account's request id is never confirmed. Role checks happen in the
route (buyer/retailer to post, farmer to browse).

The **farmer browse** query excludes two things at once:

* ``status = 'closed'`` — the requester withdrew it; and
* requests whose ``required_by`` is before **today in India**, which are useless to a
  farmer even though nobody closed them.

Expiry is applied here, not stored, so a request stays open until its owner closes it and
the owner's own history is unaffected by the passing of time.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.activity import india_today
from app.core.crops import normalize_crop, normalize_district
from app.core.order_status import OrderStatus
from app.core.payments import money  # one quantiser for INR amounts
from app.core.purchase import MAX_QUANTITY_KG, MAX_PRICE_PER_KG, RequestStatus, validate_required_by
from app.core.units import QuantityUnit, to_kg
from app.models.purchase import PurchaseRequest
from app.models.order import Order
from app.models.user import User


def _not_found() -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, detail="Request not found")


def _unprocessable(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=detail)


def _conflict(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, detail=detail)


# --- ownership --------------------------------------------------------------


def get_owned(db: Session, request_id: int, user: User) -> PurchaseRequest:
    """Load a request the caller posted; anything else is a 404."""
    req = db.get(PurchaseRequest, request_id)
    if req is None or req.requester_id != user.id:
        raise _not_found()
    return req


def get_visible(db: Session, request_id: int, user: User) -> PurchaseRequest:
    """A request is visible to its owner **or** to any farmer while it is live."""
    req = db.get(PurchaseRequest, request_id)
    if req is None:
        raise _not_found()
    if req.requester_id == user.id:
        return req
    if _is_live(req, today=india_today()):
        return req
    raise _not_found()


def _is_live(req: PurchaseRequest, *, today: date) -> bool:
    return req.status == RequestStatus.OPEN.value and req.required_by >= today


# --- reads ------------------------------------------------------------------


def _apply_filters(conditions: list, crop: str | None, district: str | None) -> None:
    # Crops and districts are stored normalised, so a raw query value is normalised too.
    if crop:
        conditions.append(PurchaseRequest.crop == normalize_crop(crop))
    if district:
        conditions.append(PurchaseRequest.district == normalize_district(district))


def search_open(
    db: Session,
    *,
    crop: str | None,
    district: str | None,
    limit: int,
    offset: int,
    today: date | None = None,
) -> tuple[list[PurchaseRequest], int]:
    """Open requests a farmer can act on: not closed, and not past their required-by day."""
    day = today or india_today()
    conditions = [
        PurchaseRequest.status == RequestStatus.OPEN.value,
        PurchaseRequest.required_by >= day,
    ]
    # A fully filled request is no longer useful to farmers, even though nobody closed it.
    # Remaining is derived, so this is a correlated subquery rather than a stored counter.
    conditions.append(
        PurchaseRequest.quantity_kg
        > select(func.coalesce(func.sum(Order.quantity_kg), 0))
        .where(
            Order.request_id == PurchaseRequest.id,
            Order.status.in_((OrderStatus.CONFIRMED.value, OrderStatus.COMPLETED.value)),
        )
        .scalar_subquery()
    )
    _apply_filters(conditions, crop, district)

    total = db.scalar(select(func.count()).select_from(PurchaseRequest).where(*conditions)) or 0
    items = (
        db.scalars(
            select(PurchaseRequest)
            .where(*conditions)
            .order_by(PurchaseRequest.required_by.asc(), PurchaseRequest.id.desc())
            .limit(limit)
            .offset(offset)
        ).all()
    )
    return list(items), total


def list_mine(
    db: Session,
    user: User,
    *,
    include_closed: bool,
    crop: str | None,
    district: str | None,
    limit: int,
    offset: int,
) -> tuple[list[PurchaseRequest], int]:
    """The requester's own history — closed and expired requests included by default."""
    conditions = [PurchaseRequest.requester_id == user.id]
    if not include_closed:
        conditions.append(PurchaseRequest.status == RequestStatus.OPEN.value)
    _apply_filters(conditions, crop, district)

    total = db.scalar(select(func.count()).select_from(PurchaseRequest).where(*conditions)) or 0
    items = (
        db.scalars(
            select(PurchaseRequest)
            .where(*conditions)
            .order_by(PurchaseRequest.created_at.desc(), PurchaseRequest.id.desc())
            .limit(limit)
            .offset(offset)
        ).all()
    )
    return list(items), total


def remaining(db: Session, req: PurchaseRequest):
    """Kg still needed, derived from confirmed/completed fulfilment (Phase 21).

    Imported lazily to avoid a cycle: the offer service owns the definition.
    """
    from app.services import offer as offer_service

    return offer_service.remaining_kg(db, req)


def requester_names(db: Session, requests: list[PurchaseRequest]) -> dict[int, str]:
    ids = {r.requester_id for r in requests}
    if not ids:
        return {}
    rows = db.execute(select(User.id, User.name).where(User.id.in_(ids))).all()
    return {uid: name for uid, name in rows}


# --- writes -----------------------------------------------------------------


def _validated_quantity(quantity: Decimal, unit: QuantityUnit) -> Decimal:
    kg = to_kg(quantity, unit)
    if kg > MAX_QUANTITY_KG:
        raise _unprocessable(f"quantity exceeds maximum of {MAX_QUANTITY_KG} kg")
    if (kg * 1000) % 1 != 0:
        raise _unprocessable("quantity supports at most 3 decimal places (grams)")
    return kg


def _validated_price(price: Decimal) -> Decimal:
    if price > MAX_PRICE_PER_KG:
        raise _unprocessable(f"max_price_per_kg exceeds maximum of {MAX_PRICE_PER_KG}")
    if price.as_tuple().exponent < -2:  # type: ignore[operator]
        raise _unprocessable("max_price_per_kg supports at most 2 decimal places")
    return money(price)


def create(
    db: Session,
    user: User,
    *,
    crop: str,
    quantity: Decimal,
    unit: QuantityUnit,
    district: str,
    max_price_per_kg: Decimal,
    required_by: date,
    notes: str | None,
) -> PurchaseRequest:
    try:
        validate_required_by(required_by, today=india_today())
    except ValueError as exc:
        raise _unprocessable(str(exc)) from exc

    req = PurchaseRequest(
        requester_id=user.id,
        crop=crop,
        district=district,
        quantity_kg=_validated_quantity(quantity, unit),
        input_quantity=quantity,
        input_unit=unit.value,
        max_price_per_kg=_validated_price(max_price_per_kg),
        required_by=required_by,
        status=RequestStatus.OPEN.value,
        notes=notes,
    )
    db.add(req)
    db.flush()
    return req


def update(
    db: Session,
    req: PurchaseRequest,
    *,
    crop: str | None,
    quantity: Decimal | None,
    unit: QuantityUnit | None,
    district: str | None,
    max_price_per_kg: Decimal | None,
    required_by: date | None,
    notes: str | None,
    notes_set: bool,
) -> PurchaseRequest:
    if req.status == RequestStatus.CLOSED.value:
        raise _conflict("A closed request can no longer be edited")

    if required_by is not None:
        try:
            validate_required_by(required_by, today=india_today())
        except ValueError as exc:
            raise _unprocessable(str(exc)) from exc
        req.required_by = required_by
    if crop is not None:
        req.crop = crop
    if district is not None:
        req.district = district
    if max_price_per_kg is not None:
        req.max_price_per_kg = _validated_price(max_price_per_kg)
    if quantity is not None:
        effective_unit = unit or QuantityUnit(req.input_unit)
        req.quantity_kg = _validated_quantity(quantity, effective_unit)
        req.input_quantity = quantity
        req.input_unit = effective_unit.value
    if notes_set:
        req.notes = notes
    db.flush()
    return req


def close(db: Session, req: PurchaseRequest) -> PurchaseRequest:
    if req.status == RequestStatus.CLOSED.value:
        raise _conflict("Request is already closed")
    req.status = RequestStatus.CLOSED.value
    req.closed_at = datetime.now(UTC)
    db.flush()
    return req


__all__ = [
    "close",
    "create",
    "get_owned",
    "get_visible",
    "list_mine",
    "requester_names",
    "search_open",
    "update",
]
