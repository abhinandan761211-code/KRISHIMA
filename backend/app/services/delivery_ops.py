"""Trip quotes and delivery proof (Phase 11).

Role rules (enforced here, surfaced by the API as 404 for non-parties and 403 for a party
acting out of turn, matching Phases 3, 8A and 10):

| Action | Who |
| --- | --- |
| submit / revise a trip quote | the **assigned transporter** of the shipment |
| read the quote | owning farmer, buyer, assigned transporter |
| accept / decline the quote | the **owning farmer** (accepting records the delivery charge) |
| attach delivery proof | the **assigned transporter**, at the ``delivered`` transition |
| read the delivery proof | owning farmer, buyer, assigned transporter |

Locking
-------
Every quote mutation takes the **order row** lock first (``lock_order``), then the quote
row. Accepting a quote additionally writes the payment row through
``payments.set_delivery_charge``, which takes the payment row lock **after** the order
row — the exact order ``submit_payment`` uses. That is what makes a quote acceptance and
a payment submission serialise instead of interleaving.

Idempotency
-----------
* Re-sending the **same** amount while a quote is open returns the open quote unchanged
  (``created=False``) — a retry over a weak network is harmless.
* A **different** amount supersedes the open quote and creates a new one.
* Accepting twice returns the first decision unchanged; declining an accepted quote is a
  ``409`` (the charge is already recorded).
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.delivery import (
    PROOF_ALLOWED_MIME,
    PROOF_MAX_BYTES,
    PROOF_NOTE_MAX_LENGTH,
    DeliveryProof,
    QuoteStatus,
)
from app.core.order_status import OrderStatus, ShipmentStatus
from app.core.payments import money
from app.models.delivery import ShipmentDeliveryProof, ShipmentQuote
from app.models.order import Order, Shipment
from app.models.user import User
from app.services import storage
from app.services.notifications import (
    notify_delivery_proof,
    notify_quote_decided,
    notify_quote_received,
)
from app.services.payments import set_delivery_charge


def _not_found(detail: str = "Shipment not found") -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, detail=detail)


def _forbidden(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_403_FORBIDDEN, detail=detail)


def _conflict(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, detail=detail)


def open_quote_for(db: Session, order_id: int) -> ShipmentQuote | None:
    return db.scalars(
        select(ShipmentQuote).where(
            ShipmentQuote.order_id == order_id,
            ShipmentQuote.status == QuoteStatus.QUOTED.value,
        )
    ).first()


def latest_quote_for(db: Session, order_id: int) -> ShipmentQuote | None:
    """The quote a screen should show: the open one, else the most recent decision."""
    return db.scalars(
        select(ShipmentQuote)
        .where(ShipmentQuote.order_id == order_id)
        .order_by(ShipmentQuote.id.desc())
    ).first()


def quote_history(db: Session, order_id: int) -> list[ShipmentQuote]:
    return list(
        db.scalars(
            select(ShipmentQuote)
            .where(ShipmentQuote.order_id == order_id)
            .order_by(ShipmentQuote.id)
        ).all()
    )


def _require_quoteable(order: Order, shipment: Shipment) -> None:
    if order.status not in (OrderStatus.CONFIRMED.value, OrderStatus.COMPLETED.value):
        if order.status == OrderStatus.CANCELLED.value:
            raise _conflict("This order was cancelled; there is no trip to quote")
        raise _conflict(
            f"A trip can be quoted once the farmer confirmed the order (order is '{order.status}')"
        )
    if shipment.status in (ShipmentStatus.DELIVERED.value, ShipmentStatus.CANCELLED.value):
        raise _conflict("The delivery is already finished; it cannot be quoted")


# --- quotes -----------------------------------------------------------------


def submit_quote(
    db: Session,
    order: Order,
    shipment: Shipment,
    transporter: User,
    *,
    amount: Decimal,
    note: str | None,
) -> tuple[ShipmentQuote, bool]:
    """The assigned transporter quotes a fixed trip amount. Returns ``(quote, created)``."""
    if shipment.transporter_id != transporter.id:
        # Another transporter is not a party to this shipment.
        raise _not_found()
    _require_quoteable(order, shipment)

    value = money(amount)
    if value <= 0:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, detail="A trip quote must be greater than zero"
        )

    existing = db.scalars(
        select(ShipmentQuote)
        .where(
            ShipmentQuote.order_id == order.id,
            ShipmentQuote.status == QuoteStatus.QUOTED.value,
        )
        .with_for_update()
    ).first()

    if existing is not None:
        if money(existing.amount) == value and (existing.note or None) == (note or None):
            return existing, False  # exact retry
        # A revised quote supersedes the open one; both rows stay on the record.
        existing.status = QuoteStatus.SUPERSEDED.value
        existing.revised_by = transporter.id
        db.flush()

    quote = ShipmentQuote(
        order_id=order.id,
        shipment_id=shipment.id,
        transporter_id=transporter.id,
        amount=value,
        note=note,
        status=QuoteStatus.QUOTED.value,
    )
    db.add(quote)
    try:
        db.flush()
    except IntegrityError:
        # A concurrent submission won the one-open-quote index; resolve to it.
        db.rollback()
        won = open_quote_for(db, order.id)
        if won is None:  # pragma: no cover
            raise
        if money(won.amount) == value:
            return won, False
        raise _conflict("Another quote was submitted at the same time; reload the order") from None

    revision = len(quote_history(db, order.id))
    notify_quote_received(db, order, shipment, amount=value, revision=revision)
    db.flush()
    return quote, True


def decide_quote(
    db: Session,
    order: Order,
    quote: ShipmentQuote,
    farmer: User,
    *,
    accept: bool,
) -> tuple[ShipmentQuote, bool]:
    """The owning farmer accepts (recording the charge) or declines. ``(quote, changed)``.

    Accepting writes the delivery charge through the same function the manual path uses,
    so a payment submitted at the same moment serialises on the same locks.
    """
    if order.farmer_id != farmer.id:
        if farmer.id == order.buyer_id:
            raise _forbidden("Only the farmer can accept or decline this trip quote")
        raise _not_found()

    if quote.status == QuoteStatus.QUOTED.value:
        pass
    elif accept and quote.status == QuoteStatus.ACCEPTED.value:
        return quote, False  # a double tap on accept is harmless
    elif not accept and quote.status == QuoteStatus.DECLINED.value:
        return quote, False
    else:
        raise _conflict(f"This quote is '{quote.status}' and can no longer be decided")

    if accept:
        set_delivery_charge(
            db,
            order,
            farmer,
            delivery_charge=quote.amount,
            actor_label="quote_accepted",
            quoted_amount=quote.amount,
        )
        quote.status = QuoteStatus.ACCEPTED.value
    else:
        quote.status = QuoteStatus.DECLINED.value
    quote.decided_by = farmer.id
    quote.decided_at = datetime.now(UTC)
    shipment = db.get(Shipment, quote.shipment_id)
    if shipment is not None:
        notify_quote_decided(db, order, shipment, quote_id=quote.id, accepted=accept)
    db.flush()
    return quote, True


# --- delivery proof ---------------------------------------------------------


def proof_for(db: Session, shipment_id: int) -> ShipmentDeliveryProof | None:
    return db.scalars(
        select(ShipmentDeliveryProof).where(ShipmentDeliveryProof.shipment_id == shipment_id)
    ).first()


def photo_upload_path(order_id: int, shipment_id: int, mime_type: str) -> str:
    extension = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}[mime_type]
    return storage.build_proof_path(order_id, shipment_id, extension)


def require_transporter(shipment: Shipment, transporter: User) -> None:
    if shipment.transporter_id != transporter.id:
        raise _not_found()


def verify_photo(storage_path: str) -> tuple[str, int]:
    """Check the stored object is a real, small image. Returns ``(mime_type, size)``."""
    info = storage.object_info(storage_path, bucket=_proof_bucket())
    if info is None or not info.get("size"):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="No uploaded photo was found; upload the image before delivering",
        )
    size = int(info["size"])
    if size > PROOF_MAX_BYTES:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                f"The photo is {size / (1024 * 1024):.1f} MB, above the "
                f"{PROOF_MAX_BYTES / (1024 * 1024):.0f} MB limit"
            ),
        )
    head = storage.read_object_head(storage_path, length=16, bucket=_proof_bucket())
    ok, sniffed = storage.looks_like_image(head)
    mime = (info.get("mimetype") or sniffed or "").lower()
    if not ok or mime not in PROOF_ALLOWED_MIME:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="The uploaded file is not a JPEG, PNG or WebP image",
        )
    return mime, size


def record_delivery_proof(
    db: Session,
    order: Order,
    shipment: Shipment,
    transporter: User,
    *,
    note: str | None,
    storage_path: str | None,
    mime_type: str | None,
    size_bytes: int | None,
) -> ShipmentDeliveryProof | None:
    """Attach the optional proof to a delivered shipment. Safe to call on every retry."""
    if shipment.transporter_id != transporter.id:
        raise _not_found()
    note = (note or "").strip() or None
    if note is not None and len(note) > PROOF_NOTE_MAX_LENGTH:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"A delivery note may be at most {PROOF_NOTE_MAX_LENGTH} characters",
        )
    if storage_path is None and note is None:
        return None  # nothing attached: a perfectly normal delivery

    kind = DeliveryProof.PHOTO.value if storage_path else DeliveryProof.NOTE.value
    existing = proof_for(db, shipment.id)
    if existing is not None:
        return existing  # a retry keeps the first proof; proof is evidence, not editable

    proof = ShipmentDeliveryProof(
        order_id=order.id,
        shipment_id=shipment.id,
        added_by=transporter.id,
        proof_kind=kind,
        note=note,
        storage_path=storage_path,
        mime_type=mime_type,
        size_bytes=size_bytes,
    )
    db.add(proof)
    db.flush()
    notify_delivery_proof(db, order, shipment, has_photo=storage_path is not None)
    return proof


def proof_read(proof: ShipmentDeliveryProof):
    """Pydantic view of a proof, including a short-lived signed photo URL."""
    from app.core.config import settings
    from app.schemas.delivery import ProofRead

    url = proof_photo_url(proof)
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


def proof_photo_url(proof: ShipmentDeliveryProof) -> str | None:
    """Short-lived signed URL for the proof photo, or ``None``."""
    if not proof.storage_path or not storage.proof_storage_configured():
        return None
    try:
        return storage.create_signed_playback_url(
            proof.storage_path,
            expires_in=_proof_ttl(),
            bucket=_proof_bucket(),
        )
    except storage.StorageError:
        return None


def _proof_bucket() -> str:
    from app.core.config import settings

    return settings.supabase_proof_bucket


def _proof_ttl() -> int:
    from app.core.config import settings

    return settings.proof_url_ttl_seconds
