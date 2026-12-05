"""Order quality records: inspections and certificates (Buyer Workspace).

Access is **party-only** (the buyer or the owning farmer); a transporter and any other buyer
get a 404. Attachments live in the private delivery-proof bucket and are read back through
short-lived signed URLs, the same pattern as delivery proof.

Writes lock the order row first (the app's global order → shipment lock order) so a quality
record cannot interleave with a cancellation.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.order_quality import CERTIFICATE_KINDS, INSPECTION_RESULTS
from app.models.order import Order
from app.models.order_quality import OrderCertificate, OrderInspection
from app.models.user import User
from app.services import storage


def _not_found(what: str = "Order") -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, detail=f"{what} not found")


def _unprocessable(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=detail)


def party_order(db: Session, order_id: int, user: User) -> Order:
    """The order if the caller is its buyer or farmer; otherwise 404."""
    order = db.get(Order, order_id)
    if order is None or user.id not in (order.buyer_id, order.farmer_id):
        raise _not_found()
    return order


def _assert_quality_phase(order: Order) -> None:
    """Quality records attach to a sale that actually exists (confirmed or completed)."""
    if order.status not in ("confirmed", "completed"):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail="Quality records can only be added once the order is confirmed",
        )


# --- inspections --------------------------------------------------------------


def list_inspections(db: Session, order: Order) -> list[OrderInspection]:
    return list(
        db.scalars(
            select(OrderInspection)
            .where(OrderInspection.order_id == order.id)
            .order_by(OrderInspection.id.desc())
        ).all()
    )


def add_inspection(
    db: Session,
    order: Order,
    user: User,
    *,
    inspector_name: str,
    result: str,
    grade: str | None,
    notes: str | None,
    storage_path: str | None,
    mime_type: str | None,
    size_bytes: int | None,
) -> OrderInspection:
    _assert_quality_phase(order)
    if result not in INSPECTION_RESULTS:
        raise _unprocessable(f"result must be one of: {', '.join(INSPECTION_RESULTS)}")
    if grade is not None and grade not in ("A", "B", "C"):
        raise _unprocessable("grade must be A, B or C")
    record = OrderInspection(
        order_id=order.id,
        recorded_by=user.id,
        inspector_name=inspector_name.strip(),
        result=result,
        grade=grade,
        notes=notes,
        storage_path=storage_path,
        mime_type=mime_type,
        size_bytes=size_bytes,
    )
    db.add(record)
    db.flush()
    return record


def inspection_attachment_url(record: OrderInspection) -> str | None:
    if not record.storage_path or not storage.proof_storage_configured():
        return None
    try:
        return storage.create_signed_playback_url(
            record.storage_path,
            expires_in=settings.proof_url_ttl_seconds,
            bucket=settings.supabase_proof_bucket,
        )
    except storage.StorageError:
        return None


# --- certificates -------------------------------------------------------------


def list_certificates(db: Session, order: Order) -> list[OrderCertificate]:
    return list(
        db.scalars(
            select(OrderCertificate)
            .where(OrderCertificate.order_id == order.id)
            .order_by(OrderCertificate.id.desc())
        ).all()
    )


def add_certificate(
    db: Session,
    order: Order,
    user: User,
    *,
    kind: str,
    issuer: str,
    reference_number: str | None,
    valid_from: date | None,
    valid_until: date | None,
    storage_path: str | None,
    mime_type: str | None,
    size_bytes: int | None,
) -> OrderCertificate:
    _assert_quality_phase(order)
    if kind not in CERTIFICATE_KINDS:
        raise _unprocessable(f"kind must be one of: {', '.join(CERTIFICATE_KINDS)}")
    if valid_from and valid_until and valid_until < valid_from:
        raise _unprocessable("valid_until cannot be before valid_from")
    record = OrderCertificate(
        order_id=order.id,
        added_by=user.id,
        kind=kind,
        issuer=issuer.strip(),
        reference_number=reference_number,
        valid_from=valid_from,
        valid_until=valid_until,
        storage_path=storage_path,
        mime_type=mime_type,
        size_bytes=size_bytes,
    )
    db.add(record)
    db.flush()
    return record


def certificate_attachment_url(record: OrderCertificate) -> str | None:
    if not record.storage_path or not storage.proof_storage_configured():
        return None
    try:
        return storage.create_signed_playback_url(
            record.storage_path,
            expires_in=settings.proof_url_ttl_seconds,
            bucket=settings.supabase_proof_bucket,
        )
    except storage.StorageError:
        return None
