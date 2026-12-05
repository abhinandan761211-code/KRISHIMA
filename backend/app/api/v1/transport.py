"""Transport Services: transporter discovery and standalone bookings.

| Method | Path | Who |
| --- | --- | --- |
| `PUT`  | `/transporters/me/profile` | transporter — create/replace own profile |
| `GET`  | `/transporters/me/profile` | transporter |
| `GET`  | `/transporters` | any signed-in — discovery by district + vehicle type |
| `POST` | `/transport-bookings` | farmer/buyer/retailer — book a transporter |
| `GET`  | `/transport-bookings/mine` | requester — own bookings |
| `GET`  | `/transport-bookings/assigned` | transporter — bookings assigned to them |
| `GET`  | `/transport-bookings/{id}` | the two parties only (else 404) |
| `POST` | `/transport-bookings/{id}/quote` | assigned transporter |
| `POST` | `/transport-bookings/{id}/accept` | requester |
| `POST` | `/transport-bookings/{id}/status` | assigned transporter (pickup → transit → delivered) |
| `POST` | `/transport-bookings/{id}/proof/upload-url` | assigned transporter, before delivery |
| `POST` | `/transport-bookings/{id}/cancel` | either party before delivery |

Exact locations, contact and proof are visible only to the request's two parties.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import func, select

from app.api.deps import CurrentUser, DbSession, require_any_role, require_roles
from app.core.config import settings
from app.core.delivery import PROOF_ALLOWED_MIME
from app.core.roles import Role
from app.core.transport import TransportBookingStatus
from app.models.transport import TransportBooking
from app.models.user import User
from app.schemas.transport import (
    TransportBookingCreate,
    TransportBookingDetail,
    TransportEventRead,
    TransportBookingPage,
    TransportQuoteSubmit,
    TransportBookingRead,
    TransportStatusUpdate,
    TransportProofRead,
    TransporterProfilePage,
    TransporterProfileRead,
    TransporterProfileWrite,
)
from app.services import storage
from app.services import transport as service

router = APIRouter(tags=["transport"])

TransporterUser = Annotated[User, Depends(require_roles(Role.TRANSPORTER))]
Requester = Annotated[User, Depends(require_any_role(Role.FARMER, Role.BUYER, Role.RETAILER))]


def _detail(db: DbSession, booking: TransportBooking, user: User) -> TransportBookingDetail:
    data = TransportBookingDetail.model_validate(booking)
    data.events = [TransportEventRead.model_validate(e) for e in service.events(db, booking.id)]
    data.viewer_role = service.role_for(booking, user)
    proof = service.proof_for(db, booking.id)
    if proof is not None:
        data.delivery_proof = TransportProofRead(
            has_photo=proof.storage_path is not None,
            note=proof.note,
            mime_type=proof.mime_type,
            photo_url=service.proof_photo_url(proof),
            photo_expires_in=settings.proof_url_ttl_seconds if proof.storage_path else None,
        )
    return data


# --- transporter profiles -----------------------------------------------------


@router.put(
    "/transporters/me/profile",
    response_model=TransporterProfileRead,
    summary="Create or replace your transporter profile (transporter)",
    responses={403: {"description": "Account lacks the transporter role"}},
)
def upsert_profile(
    payload: TransporterProfileWrite, transporter: TransporterUser, db: DbSession
) -> TransporterProfileRead:
    profile = service.upsert_profile(
        db,
        transporter,
        company_name=payload.company_name.strip(),
        service_districts=payload.service_districts,
        vehicle_types=list(payload.vehicle_types),
        base_fee=payload.base_fee,
        about=payload.about,
        is_accepting=payload.is_accepting,
    )
    db.commit()
    db.refresh(profile)
    return TransporterProfileRead.model_validate(profile)


@router.get(
    "/transporters/me/profile",
    response_model=TransporterProfileRead,
    summary="Your transporter profile",
    responses={404: {"description": "No profile yet"}},
)
def my_profile(transporter: TransporterUser, db: DbSession) -> TransporterProfileRead:
    profile = service.my_profile(db, transporter)
    if profile is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="No transporter profile yet")
    return TransporterProfileRead.model_validate(profile)


@router.get(
    "/transporters",
    response_model=TransporterProfilePage,
    summary="Discover transporters by service district and vehicle type",
)
def discover(
    current_user: CurrentUser,
    db: DbSession,
    district: Annotated[str | None, Query()] = None,
    vehicle_type: Annotated[
        str | None,
        Query(pattern="^(truck|tempo|tractor_trolley|pickup|van|other)$"),
    ] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> TransporterProfilePage:
    items, total = service.discover(
        db, district=district, vehicle_type=vehicle_type, limit=limit, offset=offset
    )
    return TransporterProfilePage(
        items=[TransporterProfileRead.model_validate(p) for p in items],
        total=total,
        limit=limit,
        offset=offset,
    )


# --- bookings -----------------------------------------------------------------


@router.post(
    "/transport-bookings",
    response_model=TransportBookingRead,
    status_code=status.HTTP_201_CREATED,
    summary="Book a transporter to move goods (farmer/buyer/retailer)",
    responses={
        200: {"description": "Identical idempotency_key — the original booking is returned"},
        409: {"description": "You cannot book your own service"},
        422: {"description": "Transporter has no profile, or invalid details"},
    },
)
def create_booking(
    payload: TransportBookingCreate, requester: Requester, db: DbSession, response: Response
) -> TransportBookingRead:
    booking, created = service.create_booking(
        db,
        requester,
        transporter_id=payload.transporter_id,
        vehicle_type=payload.vehicle_type,
        weight_kg=payload.weight_kg,
        pickup_date=payload.pickup_date,
        pickup_location=payload.pickup_location,
        delivery_location=payload.delivery_location,
        pickup_district=" ".join(payload.pickup_district.lower().split()),
        delivery_district=" ".join(payload.delivery_district.lower().split()),
        contact_phone=payload.contact_phone,
        notes=payload.notes,
        idempotency_key=payload.idempotency_key,
    )
    db.commit()
    db.refresh(booking)
    if not created:
        response.status_code = status.HTTP_200_OK
    return TransportBookingRead.model_validate(booking)


@router.get(
    "/transport-bookings/mine",
    response_model=TransportBookingPage,
    summary="Your transport bookings (requester)",
)
def my_bookings(
    requester: Requester,
    db: DbSession,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> TransportBookingPage:
    return _page(db, TransportBooking.requester_id == requester.id, limit, offset)


@router.get(
    "/transport-bookings/assigned",
    response_model=TransportBookingPage,
    summary="Bookings assigned to you (transporter)",
)
def assigned_bookings(
    transporter: TransporterUser,
    db: DbSession,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> TransportBookingPage:
    return _page(db, TransportBooking.transporter_id == transporter.id, limit, offset)


def _page(db, condition, limit: int, offset: int) -> TransportBookingPage:
    total = db.scalar(select(func.count()).select_from(TransportBooking).where(condition)) or 0
    items = db.scalars(
        select(TransportBooking)
        .where(condition)
        .order_by(TransportBooking.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return TransportBookingPage(
        items=[TransportBookingRead.model_validate(b) for b in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/transport-bookings/{booking_id}",
    response_model=TransportBookingDetail,
    summary="One booking with its events and proof (the two parties only)",
    responses={404: {"description": "Booking not found, or you are not a party"}},
)
def read_booking(booking_id: int, current_user: CurrentUser, db: DbSession) -> TransportBookingDetail:
    booking = service.get_booking(db, booking_id)
    service.role_for(booking, current_user)  # 404 for non-parties
    return _detail(db, booking, current_user)


@router.post(
    "/transport-bookings/{booking_id}/quote",
    response_model=TransportBookingRead,
    summary="Quote a price for a booking (assigned transporter); idempotent",
    responses={
        200: {"description": "Identical retry — the existing quote is unchanged"},
        404: {"description": "Booking not found, or not assigned to you"},
        409: {"description": "Already accepted / cancelled"},
    },
)
def quote(
    booking_id: int,
    payload: TransportQuoteSubmit,
    transporter: TransporterUser,
    db: DbSession,
    response: Response,
) -> TransportBookingRead:
    booking, created = service.quote(
        db, transporter, booking_id=booking_id, amount=payload.amount, note=payload.note
    )
    db.commit()
    db.refresh(booking)
    if not created:
        response.status_code = status.HTTP_200_OK
    return TransportBookingRead.model_validate(booking)


@router.post(
    "/transport-bookings/{booking_id}/accept",
    response_model=TransportBookingRead,
    summary="Accept a transporter's quote (requester)",
    responses={
        200: {"description": "Already accepted"},
        404: {"description": "Booking not found, or not yours"},
        409: {"description": "Not quoted yet, or cancelled"},
    },
)
def accept(
    booking_id: int, requester: Requester, db: DbSession, response: Response
) -> TransportBookingRead:
    booking, created = service.accept(db, requester, booking_id=booking_id)
    db.commit()
    db.refresh(booking)
    if not created:
        response.status_code = status.HTTP_200_OK
    return TransportBookingRead.model_validate(booking)


@router.post(
    "/transport-bookings/{booking_id}/status",
    response_model=TransportBookingDetail,
    summary="Advance a booking: picked_up → in_transit → delivered (transporter)",
    responses={
        404: {"description": "Booking not found, or not assigned to you"},
        409: {"description": "Invalid transition, or the booking is terminal"},
        422: {"description": "Proof path invalid, or unsupported image"},
        503: {"description": "Proof storage not configured (only if a photo is sent)"},
    },
)
def update_status(
    booking_id: int,
    payload: TransportStatusUpdate,
    transporter: TransporterUser,
    db: DbSession,
) -> TransportBookingDetail:
    target = TransportBookingStatus(payload.status)
    proof = None
    if target == TransportBookingStatus.DELIVERED and (
        payload.proof_storage_path or payload.delivery_note
    ):
        proof = _proof(db, booking_id, payload, transporter)
    booking = service.advance(db, transporter, booking_id=booking_id, target=target, proof=proof)
    db.commit()
    db.refresh(booking)
    return _detail(db, booking, transporter)


def _proof(db, booking_id: int, payload: TransportStatusUpdate, transporter: User) -> dict:
    path = payload.proof_storage_path
    if path is None:
        return {"note": payload.delivery_note, "storage_path": None}
    if not path.startswith(f"proofs/transport/{booking_id}/") or ".." in path:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="proof_storage_path does not belong to this booking",
        )
    storage.require_proof_storage()
    try:
        mime_type, size = service.verify_proof_photo(path)
    except storage.StorageError as exc:  # pragma: no cover - network
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail=f"Storage error: {exc}") from exc
    return {
        "note": payload.delivery_note,
        "storage_path": path,
        "mime_type": mime_type,
        "size_bytes": size,
    }


@router.post(
    "/transport-bookings/{booking_id}/proof/upload-url",
    summary="Signed upload URL for a delivery proof photo (assigned transporter)",
    responses={
        404: {"description": "Booking not found, or not assigned to you"},
        409: {"description": "Booking not in transit yet, or already delivered"},
        422: {"description": "Unsupported image type"},
        503: {"description": "Proof storage is not configured"},
    },
)
def proof_upload_url(
    booking_id: int,
    transporter: TransporterUser,
    db: DbSession,
    mime_type: Annotated[str, Query()] = "image/jpeg",
) -> dict:
    booking = service.get_booking(db, booking_id)
    if booking.transporter_id != transporter.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Booking not found")
    if booking.status not in (
        TransportBookingStatus.PICKED_UP.value,
        TransportBookingStatus.IN_TRANSIT.value,
    ):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail="A proof photo can be uploaded once picked up and before delivery",
        )
    mime = mime_type.lower()
    if mime not in PROOF_ALLOWED_MIME:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Unsupported image type {mime!r}; use JPEG, PNG or WebP",
        )
    storage.require_proof_storage()
    path = service.proof_upload_path(booking.id, mime)
    try:
        upload_url = storage.create_signed_upload_url(path, bucket=settings.supabase_proof_bucket)
    except storage.StorageError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail=f"Storage error: {exc}") from exc
    return {
        "upload_url": upload_url,
        "storage_path": path,
        "expires_in": settings.video_upload_url_ttl_seconds,
        "max_bytes": settings.proof_max_bytes,
        "mime_type": mime,
    }


@router.post(
    "/transport-bookings/{booking_id}/cancel",
    response_model=TransportBookingRead,
    summary="Cancel a booking before delivery (either party)",
    responses={
        404: {"description": "Booking not found, or you are not a party"},
        409: {"description": "Already delivered or cancelled"},
    },
)
def cancel(booking_id: int, current_user: CurrentUser, db: DbSession) -> TransportBookingRead:
    booking = service.cancel(db, current_user, booking_id=booking_id)
    db.commit()
    db.refresh(booking)
    return TransportBookingRead.model_validate(booking)
