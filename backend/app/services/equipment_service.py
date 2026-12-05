"""Operator-led service quotes: request → quote → accept (creates one confirmed booking).

Locking: accepting a quote locks the **equipment** row before checking the calendar, the same
lock ``confirm_rental`` takes, so an accepted quote cannot double-book a machine against a
normal confirmed rental on the same date.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.equipment import OPERATOR_SERVICE_TYPES, EquipmentType, RentalStatus
from app.core.equipment_service import ServiceQuoteStatus
from app.core.payments import money
from app.models.equipment import Equipment, EquipmentRental
from app.models.equipment_service import ServiceQuote
from app.models.user import User
from app.services import equipment as equipment_service
from app.services.equipment import today_utc


def _not_found(what: str = "Service request") -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, detail=f"{what} not found")


def _conflict(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, detail=detail)


def _unprocessable(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=detail)


def _assert_service_machine(equipment: Equipment) -> None:
    if EquipmentType(equipment.equipment_type) not in OPERATOR_SERVICE_TYPES:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                "This machine is self-rented by the hour or day. A service quote is only for "
                "operator-led services such as drone spraying."
            ),
        )


def get_quote(db: Session, quote_id: int) -> ServiceQuote:
    quote = db.get(ServiceQuote, quote_id)
    if quote is None:
        raise _not_found()
    return quote


def list_for_requester(db: Session, user: User) -> list[ServiceQuote]:
    return list(
        db.scalars(
            select(ServiceQuote)
            .where(ServiceQuote.requester_id == user.id)
            .order_by(ServiceQuote.id.desc())
        ).all()
    )


def list_for_owner(db: Session, owner: User) -> list[ServiceQuote]:
    return list(
        db.scalars(
            select(ServiceQuote)
            .where(ServiceQuote.owner_id == owner.id)
            .order_by(ServiceQuote.id.desc())
        ).all()
    )


def request_service(
    db: Session,
    requester: User,
    *,
    equipment_id: int,
    acres: Decimal,
    requested_date: date,
    notes: str | None,
) -> ServiceQuote:
    equipment = db.get(Equipment, equipment_id)
    if equipment is None or equipment.status != "active":
        raise _not_found("Equipment")
    _assert_service_machine(equipment)
    if equipment.owner_id == requester.id:
        raise _conflict("You cannot request your own service")
    if acres <= 0:
        raise _unprocessable("acres must be greater than zero")
    if requested_date < today_utc():
        raise _unprocessable("requested_date cannot be in the past")

    quote = ServiceQuote(
        equipment_id=equipment.id,
        requester_id=requester.id,
        owner_id=equipment.owner_id,
        equipment_name=equipment.name,
        district=equipment.district,
        acres=acres,
        requested_date=requested_date,
        notes=notes,
        status=ServiceQuoteStatus.REQUESTED.value,
    )
    db.add(quote)
    db.flush()
    return quote


def submit_quote(
    db: Session,
    owner: User,
    *,
    quote_id: int,
    amount: Decimal,
    note: str | None,
) -> tuple[ServiceQuote, bool]:
    quote = db.scalars(
        select(ServiceQuote).where(ServiceQuote.id == quote_id).with_for_update()
    ).first()
    if quote is None or quote.owner_id != owner.id:
        raise _not_found()
    value = money(amount)
    if value <= 0:
        raise _unprocessable("A service quote must be greater than zero")

    if quote.status == ServiceQuoteStatus.QUOTED.value:
        if money(quote.quoted_amount or 0) == value and (quote.quote_note or None) == (note or None):
            return quote, False  # exact retry
        # A revised quote is a new amount on the same row; only the latest is live.
        quote.quoted_amount = value
        quote.quote_note = note
        quote.quoted_at = datetime.now(UTC)
        db.flush()
        return quote, True
    if quote.status != ServiceQuoteStatus.REQUESTED.value:
        raise _conflict(f"This request is already {quote.status} and cannot be quoted")

    quote.quoted_amount = value
    quote.quote_note = note
    quote.quoted_at = datetime.now(UTC)
    quote.status = ServiceQuoteStatus.QUOTED.value
    db.flush()
    return quote, True


def decide(
    db: Session, requester: User, *, quote_id: int, accept: bool
) -> tuple[ServiceQuote, EquipmentRental | None]:
    """The requester accepts (creating one confirmed booking) or declines a quote."""
    quote = db.scalars(
        select(ServiceQuote).where(ServiceQuote.id == quote_id).with_for_update()
    ).first()
    if quote is None or quote.requester_id != requester.id:
        raise _not_found()

    if quote.status == ServiceQuoteStatus.ACCEPTED.value and quote.rental_id is not None:
        return quote, db.get(EquipmentRental, quote.rental_id)
    if quote.status != ServiceQuoteStatus.QUOTED.value:
        raise _conflict(f"This request is {quote.status}; only a quoted request can be decided")

    if not accept:
        quote.status = ServiceQuoteStatus.DECLINED.value
        quote.decided_at = datetime.now(UTC)
        db.flush()
        return quote, None

    equipment = equipment_service.lock_equipment(db, quote.equipment_id)
    if equipment.status != "active":
        raise _conflict("The operator has paused this service; it cannot be accepted now")
    start = quote.requested_date
    end = start + timedelta(days=1)  # a one-day service window on the calendar
    if not equipment_service.is_available(db, equipment.id, start, end):
        raise _conflict("That date is no longer available for this machine")
    from app.services.equipment_maintenance import assert_not_under_maintenance

    assert_not_under_maintenance(db, equipment.id, start, end)

    rental = EquipmentRental(
        equipment_id=equipment.id,
        renter_id=requester.id,
        owner_id=equipment.owner_id,
        equipment_name=equipment.name,
        equipment_type=equipment.equipment_type,
        district=equipment.district,
        daily_rate=Decimal(quote.quoted_amount or 0),
        total_amount=Decimal(quote.quoted_amount or 0),
        pricing_unit="day",
        start_date=start,
        end_date=end,
        status=RentalStatus.CONFIRMED.value,
        confirmed_at=datetime.now(UTC),
    )
    db.add(rental)
    db.flush()

    quote.status = ServiceQuoteStatus.ACCEPTED.value
    quote.decided_at = datetime.now(UTC)
    quote.rental_id = rental.id
    db.flush()
    return quote, rental


def cancel_request(db: Session, user: User, *, quote_id: int) -> ServiceQuote:
    """Either party may cancel a request that has not been accepted."""
    quote = db.scalars(
        select(ServiceQuote).where(ServiceQuote.id == quote_id).with_for_update()
    ).first()
    if quote is None or user.id not in (quote.requester_id, quote.owner_id):
        raise _not_found()
    if quote.status in (ServiceQuoteStatus.ACCEPTED.value, ServiceQuoteStatus.CANCELLED.value):
        raise _conflict(f"This request is {quote.status} and cannot be cancelled")
    quote.status = ServiceQuoteStatus.CANCELLED.value
    quote.decided_at = datetime.now(UTC)
    db.flush()
    return quote
