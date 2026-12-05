"""Trip quotes and delivery proof (Phase 11).

Quotes live on a shipment and are read at order level:

| Method | Path | Who |
| --- | --- | --- |
| `POST` | `/shipments/{id}/quote` | the assigned transporter |
| `GET` | `/orders/{id}/quote` | owning farmer, buyer, assigned transporter |
| `POST` | `/quotes/{id}/accept` | owning farmer |
| `POST` | `/quotes/{id}/decline` | owning farmer |

Delivery proof is attached when the shipment is marked delivered:

| Method | Path | Who |
| --- | --- | --- |
| `POST` | `/shipments/{id}/proof/upload-url` | the assigned transporter (before delivery) |
| `GET` | `/orders/{id}/proof` | owning farmer, buyer, assigned transporter |

The photo itself goes browser → Supabase Storage with a signed URL for a **server-chosen**
path; only the parties to the order can read it back through a short-lived signed link.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import CurrentUser, DbSession, require_roles
from app.core.config import settings
from app.core.delivery import PROOF_ALLOWED_MIME
from app.core.roles import Role
from app.models.delivery import ShipmentQuote
from app.models.order import Order, Shipment
from app.models.user import User
from app.schemas.delivery import (
    ProofRead,
    ProofUploadRequest,
    ProofUploadTicket,
    QuoteCreate,
    QuotePage,
    QuoteRead,
)
from app.services import delivery_ops, storage
from app.services.orders import lock_order

router = APIRouter(tags=["delivery"])

TransporterUser = Annotated[User, Depends(require_roles(Role.TRANSPORTER))]


def _shipment_for(db: Session, shipment_id: int) -> Shipment:
    shipment = db.get(Shipment, shipment_id)
    if shipment is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Shipment not found")
    return shipment


def _order_for(db: Session, order_id: int) -> Order:
    order = db.get(Order, order_id)
    if order is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Order not found")
    return order


def _party_or_404(order: Order, shipment: Shipment | None, user: User) -> None:
    allowed = {order.farmer_id, order.buyer_id}
    if shipment is not None:
        allowed.add(shipment.transporter_id)
    if user.id not in allowed:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Order not found")


# --- quotes -----------------------------------------------------------------


@router.post(
    "/shipments/{shipment_id}/quote",
    response_model=QuoteRead,
    summary="Quote a fixed trip amount (assigned transporter; idempotent on a retry)",
    responses={
        200: {"description": "The same quote was already open; returned unchanged"},
        403: {"description": "Account lacks the transporter role"},
        404: {"description": "Shipment not found or not assigned to the caller"},
        409: {"description": "Order not confirmed, cancelled, or the delivery already finished"},
        422: {"description": "Amount not positive or with more than 2 decimal places"},
    },
)
def submit_quote(
    shipment_id: int,
    payload: QuoteCreate,
    transporter: TransporterUser,
    db: DbSession,
    response: Response,
) -> QuoteRead:
    peek = db.get(Shipment, shipment_id)
    if peek is None or peek.transporter_id != transporter.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Shipment not found")
    # Same global order as payment and cancellation: order row, then shipment/quote.
    order = lock_order(db, peek.order_id)
    shipment = _shipment_for(db, shipment_id)
    quote, created = delivery_ops.submit_quote(
        db, order, shipment, transporter, amount=payload.amount, note=payload.note
    )
    db.commit()
    db.refresh(quote)
    response.status_code = status.HTTP_201_CREATED if created else status.HTTP_200_OK
    return QuoteRead.model_validate(quote)


@router.get(
    "/orders/{order_id}/quote",
    response_model=QuotePage,
    summary="Trip quotes for an order: the open one and the history (parties only)",
    responses={404: {"description": "Order not found or not visible to the caller"}},
)
def read_quotes(order_id: int, current_user: CurrentUser, db: DbSession) -> QuotePage:
    order = _order_for(db, order_id)
    shipment = db.scalars(select(Shipment).where(Shipment.order_id == order.id)).first()
    _party_or_404(order, shipment, current_user)
    items = delivery_ops.quote_history(db, order.id)
    open_quote = delivery_ops.open_quote_for(db, order.id)
    return QuotePage(
        items=[QuoteRead.model_validate(q) for q in items],
        open_quote=QuoteRead.model_validate(open_quote) if open_quote is not None else None,
    )


def _decide(db: DbSession, quote_id: int, farmer: User, *, accept: bool) -> QuoteRead:
    quote = db.scalars(
        select(ShipmentQuote).where(ShipmentQuote.id == quote_id).with_for_update()
    ).first()
    if quote is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Quote not found")
    order = lock_order(db, quote.order_id)
    decided, _changed = delivery_ops.decide_quote(db, order, quote, farmer, accept=accept)
    db.commit()
    db.refresh(decided)
    return QuoteRead.model_validate(decided)


@router.post(
    "/quotes/{quote_id}/accept",
    response_model=QuoteRead,
    summary="Accept a trip quote; the amount becomes the order's delivery charge",
    responses={
        403: {"description": "Only the farmer who sold this order can decide"},
        404: {"description": "Quote not found or not on this farmer's order"},
        409: {"description": "The quote was already declined/superseded, or payment is locked"},
    },
)
def accept_quote(quote_id: int, current_user: CurrentUser, db: DbSession) -> QuoteRead:
    return _decide(db, quote_id, current_user, accept=True)


@router.post(
    "/quotes/{quote_id}/decline",
    response_model=QuoteRead,
    summary="Decline a trip quote (the transporter may send a revision)",
    responses={403: {"description": "Only the farmer can decide"}, 404: {"description": "Not found"}},
)
def decline_quote(quote_id: int, current_user: CurrentUser, db: DbSession) -> QuoteRead:
    return _decide(db, quote_id, current_user, accept=False)


# --- delivery proof ---------------------------------------------------------


@router.post(
    "/shipments/{shipment_id}/proof/upload-url",
    response_model=ProofUploadTicket,
    summary="Signed upload URL for a delivery photo (assigned transporter, before delivery)",
    responses={
        404: {"description": "Shipment not found or not assigned to the caller"},
        409: {"description": "The shipment is not on its way yet, or already delivered"},
        422: {"description": "Unsupported image type"},
        503: {"description": "Proof storage is not configured"},
    },
)
def proof_upload_url(
    shipment_id: int, payload: ProofUploadRequest, transporter: TransporterUser, db: DbSession
) -> ProofUploadTicket:
    shipment = _shipment_for(db, shipment_id)
    delivery_ops.require_transporter(shipment, transporter)
    mime = (payload.mime_type or "").lower()
    if mime not in PROOF_ALLOWED_MIME:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Unsupported image type {mime!r}; use JPEG, PNG or WebP",
        )
    if shipment.status not in ("picked_up", "in_transit"):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail=(
                "A delivery photo can be uploaded once the goods are picked up and before "
                "the delivery is marked"
            ),
        )
    storage.require_proof_storage()

    path = delivery_ops.photo_upload_path(shipment.order_id, shipment.id, mime)
    try:
        upload_url = storage.create_signed_upload_url(path, bucket=settings.supabase_proof_bucket)
    except storage.StorageError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail=f"Storage error: {exc}") from exc
    return ProofUploadTicket(
        upload_url=upload_url,
        storage_path=path,
        expires_in=settings.video_upload_url_ttl_seconds,
        max_bytes=settings.proof_max_bytes,
        mime_type=mime,
    )


@router.get(
    "/orders/{order_id}/proof",
    response_model=ProofRead | None,
    summary="Delivery proof for an order (farmer, buyer or assigned transporter only)",
    responses={404: {"description": "Order not found or not visible to the caller"}},
)
def read_proof(order_id: int, current_user: CurrentUser, db: DbSession) -> ProofRead | None:
    order = _order_for(db, order_id)
    shipment = db.scalars(select(Shipment).where(Shipment.order_id == order.id)).first()
    _party_or_404(order, shipment, current_user)
    if shipment is None:
        return None
    proof = delivery_ops.proof_for(db, shipment.id)
    if proof is None:
        return None
    url = delivery_ops.proof_photo_url(proof)
    return ProofRead(
        proof_kind=proof.proof_kind,
        note=proof.note,
        has_photo=proof.storage_path is not None,
        mime_type=proof.mime_type,
        size_bytes=proof.size_bytes,
        added_by=proof.added_by,
        created_at=proof.created_at,
        photo_url=url,
        photo_expires_in=settings.proof_url_ttl_seconds if url else None,
    )
