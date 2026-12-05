"""Transporter discovery and standalone transport bookings (Transport Services).

Visibility: a booking's exact pickup/delivery details, contact and proof are readable only by
its **two parties** — the requester and the assigned transporter. Everyone else, including a
transporter who was not chosen, gets a **404**. Discovery (profiles) is public to signed-in
accounts, but never exposes contacts.
"""

from __future__ import annotations

from decimal import Decimal

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.transport import (
    CANCELLABLE_TRANSPORT_STATUSES,
    TRANSPORT_TRANSITIONS,
    TransportBookingStatus,
)
from app.models.transport import (
    TransportBooking,
    TransportBookingEvent,
    TransportDeliveryProof,
    TransporterProfile,
)
from app.models.user import User
from app.services import storage


def _not_found(what: str = "Booking") -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, detail=f"{what} not found")


def _conflict(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, detail=detail)


def _unprocessable(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=detail)


def _money(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"))


# --- transporter profiles ------------------------------------------------------


def my_profile(db: Session, transporter: User) -> TransporterProfile | None:
    return db.scalars(
        select(TransporterProfile).where(TransporterProfile.user_id == transporter.id)
    ).first()


def upsert_profile(
    db: Session,
    transporter: User,
    *,
    company_name: str,
    service_districts: list[str],
    vehicle_types: list[str],
    base_fee: Decimal,
    about: str | None,
    is_accepting: bool,
) -> TransporterProfile:
    profile = my_profile(db, transporter)
    if profile is None:
        profile = TransporterProfile(
            user_id=transporter.id,
            company_name=company_name,
            service_districts=service_districts,
            vehicle_types=vehicle_types,
            base_fee=_money(base_fee),
            about=about,
            is_accepting=is_accepting,
        )
        db.add(profile)
    else:
        profile.company_name = company_name
        profile.service_districts = service_districts
        profile.vehicle_types = vehicle_types
        profile.base_fee = _money(base_fee)
        profile.about = about
        profile.is_accepting = is_accepting
    db.flush()
    return profile


def discover(
    db: Session,
    *,
    district: str | None,
    vehicle_type: str | None,
    limit: int,
    offset: int,
) -> tuple[list[TransporterProfile], int]:
    from sqlalchemy import func

    stmt = select(TransporterProfile).where(TransporterProfile.is_accepting.is_(True))
    if district:
        normalised = " ".join(district.strip().lower().split())
        stmt = stmt.where(TransporterProfile.service_districts.contains([normalised]))
    if vehicle_type:
        stmt = stmt.where(TransporterProfile.vehicle_types.contains([vehicle_type]))
    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    items = list(
        db.scalars(
            stmt.order_by(TransporterProfile.base_fee.asc(), TransporterProfile.id.asc())
            .limit(limit)
            .offset(offset)
        ).all()
    )
    return items, total


# --- bookings -----------------------------------------------------------------


def get_booking(db: Session, booking_id: int) -> TransportBooking:
    booking = db.get(TransportBooking, booking_id)
    if booking is None:
        raise _not_found()
    return booking


def role_for(booking: TransportBooking, user: User) -> str:
    """``requester``/``transporter`` if the caller is a party, else 404."""
    if booking.requester_id == user.id:
        return "requester"
    if booking.transporter_id is not None and booking.transporter_id == user.id:
        return "transporter"
    raise _not_found()


def booking_for_key(db: Session, user: User, key: str | None) -> TransportBooking | None:
    if key is None:
        return None
    return db.scalars(
        select(TransportBooking).where(
            TransportBooking.requester_id == user.id, TransportBooking.idempotency_key == key
        )
    ).first()


def _record_event(
    db: Session,
    booking: TransportBooking,
    *,
    from_status: str | None,
    to_status: str,
    actor: User,
    actor_role: str,
    note: str | None = None,
) -> None:
    db.add(
        TransportBookingEvent(
            booking_id=booking.id,
            from_status=from_status,
            to_status=to_status,
            actor_id=actor.id,
            actor_role=actor_role,
            note=note,
        )
    )


def create_booking(
    db: Session,
    requester: User,
    *,
    transporter_id: int,
    vehicle_type: str,
    weight_kg: Decimal | None,
    pickup_date,
    pickup_location: str,
    delivery_location: str,
    pickup_district: str,
    delivery_district: str,
    contact_phone: str | None,
    notes: str | None,
    idempotency_key: str | None,
) -> tuple[TransportBooking, bool]:
    existing = booking_for_key(db, requester, idempotency_key)
    if existing is not None:
        return existing, False

    transporter = db.get(User, transporter_id)
    if transporter is None or my_profile(db, transporter) is None:
        raise _unprocessable("transporter_id must reference a transporter with a profile")
    if transporter.id == requester.id:
        raise _conflict("You cannot book your own transport service")

    booking = TransportBooking(
        requester_id=requester.id,
        transporter_id=transporter.id,
        vehicle_type=vehicle_type,
        weight_kg=weight_kg,
        pickup_date=pickup_date,
        pickup_location=pickup_location,
        delivery_location=delivery_location,
        pickup_district=pickup_district,
        delivery_district=delivery_district,
        contact_phone=contact_phone,
        notes=notes,
        status=TransportBookingStatus.REQUESTED.value,
        idempotency_key=idempotency_key,
    )
    db.add(booking)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        won = booking_for_key(db, requester, idempotency_key)
        if won is None:  # pragma: no cover
            raise
        return won, False
    _record_event(
        db,
        booking,
        from_status=None,
        to_status=TransportBookingStatus.REQUESTED.value,
        actor=requester,
        actor_role="requester",
    )
    db.flush()
    return booking, True


def _lock(db: Session, booking_id: int) -> TransportBooking:
    booking = db.scalars(
        select(TransportBooking).where(TransportBooking.id == booking_id).with_for_update()
    ).first()
    if booking is None:
        raise _not_found()
    return booking


def quote(
    db: Session, transporter: User, *, booking_id: int, amount: Decimal, note: str | None
) -> tuple[TransportBooking, bool]:
    booking = _lock(db, booking_id)
    if booking.transporter_id != transporter.id:
        raise _not_found()
    value = _money(amount)
    if value <= 0:
        raise _unprocessable("A transport quote must be greater than zero")

    if booking.status == TransportBookingStatus.QUOTED.value:
        if _money(booking.quoted_amount or Decimal("0")) == value and (booking.quote_note or None) == (note or None):
            return booking, False
        booking.quoted_amount = value
        booking.quote_note = note
        db.flush()
        return booking, True
    if booking.status != TransportBookingStatus.REQUESTED.value:
        raise _conflict(f"This booking is already {booking.status} and cannot be quoted")

    booking.quoted_amount = value
    booking.quote_note = note
    booking.status = TransportBookingStatus.QUOTED.value
    _record_event(
        db,
        booking,
        from_status=TransportBookingStatus.REQUESTED.value,
        to_status=TransportBookingStatus.QUOTED.value,
        actor=transporter,
        actor_role="transporter",
    )
    db.flush()
    return booking, True


def accept(db: Session, requester: User, *, booking_id: int) -> tuple[TransportBooking, bool]:
    booking = _lock(db, booking_id)
    if booking.requester_id != requester.id:
        raise _not_found()
    if booking.status == TransportBookingStatus.ACCEPTED.value:
        return booking, False
    if booking.status != TransportBookingStatus.QUOTED.value:
        raise _conflict(f"This booking is {booking.status}; only a quoted booking can be accepted")
    booking.status = TransportBookingStatus.ACCEPTED.value
    _record_event(
        db,
        booking,
        from_status=TransportBookingStatus.QUOTED.value,
        to_status=TransportBookingStatus.ACCEPTED.value,
        actor=requester,
        actor_role="requester",
    )
    db.flush()
    return booking, True


def advance(
    db: Session,
    transporter: User,
    *,
    booking_id: int,
    target: TransportBookingStatus,
    proof: dict | None = None,
) -> TransportBooking:
    """Transporter moves the booking one step forward, recording an event (and proof on
    ``delivered``)."""
    booking = _lock(db, booking_id)
    if booking.transporter_id != transporter.id:
        raise _not_found()

    db.refresh(booking)
    expected = TRANSPORT_TRANSITIONS.get(booking.status)
    if expected is None:
        raise _conflict(f"This booking is {booking.status} and cannot advance")
    if target != expected:
        raise _conflict(
            f"Invalid transition from {booking.status} to {target.value}; expected {expected.value}"
        )

    previous = booking.status
    booking.status = target.value
    _record_event(
        db,
        booking,
        from_status=previous,
        to_status=target.value,
        actor=transporter,
        actor_role="transporter",
    )
    if target == TransportBookingStatus.DELIVERED and proof is not None:
        existing = db.scalars(
            select(TransportDeliveryProof).where(
                TransportDeliveryProof.booking_id == booking.id
            )
        ).first()
        if existing is None:
            db.add(
                TransportDeliveryProof(
                    booking_id=booking.id,
                    added_by=transporter.id,
                    note=proof.get("note"),
                    storage_path=proof.get("storage_path"),
                    mime_type=proof.get("mime_type"),
                    size_bytes=proof.get("size_bytes"),
                )
            )
    db.flush()
    return booking


def cancel(db: Session, user: User, *, booking_id: int) -> TransportBooking:
    booking = _lock(db, booking_id)
    role = role_for(booking, user)
    if booking.status not in CANCELLABLE_TRANSPORT_STATUSES:
        raise _conflict(f"This booking is {booking.status} and cannot be cancelled")
    previous = booking.status
    booking.status = TransportBookingStatus.CANCELLED.value
    _record_event(
        db,
        booking,
        from_status=previous,
        to_status=TransportBookingStatus.CANCELLED.value,
        actor=user,
        actor_role=role,
    )
    db.flush()
    return booking


def events(db: Session, booking_id: int) -> list[TransportBookingEvent]:
    return list(
        db.scalars(
            select(TransportBookingEvent)
            .where(TransportBookingEvent.booking_id == booking_id)
            .order_by(TransportBookingEvent.id.asc())
        ).all()
    )


def proof_for(db: Session, booking_id: int) -> TransportDeliveryProof | None:
    return db.scalars(
        select(TransportDeliveryProof).where(
            TransportDeliveryProof.booking_id == booking_id
        )
    ).first()


def proof_upload_path(booking_id: int, mime_type: str) -> str:
    extension = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}[mime_type]
    # Reuse the private proof bucket and its ``proofs/`` prefix, namespaced per booking.
    return storage.build_proof_path(0, booking_id, extension).replace("proofs/0/", "proofs/transport/")


def verify_proof_photo(storage_path: str) -> tuple[str, int]:
    """Reuse the delivery-proof verification (same private bucket, same limits)."""
    from app.services.delivery_ops import verify_photo

    return verify_photo(storage_path)


def proof_photo_url(proof: TransportDeliveryProof) -> str | None:
    if not proof.storage_path or not storage.proof_storage_configured():
        return None
    try:
        return storage.create_signed_playback_url(
            proof.storage_path,
            expires_in=settings.proof_url_ttl_seconds,
            bucket=settings.supabase_proof_bucket,
        )
    except storage.StorageError:
        return None
