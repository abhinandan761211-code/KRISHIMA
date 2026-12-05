"""Soil health record services (Phase 16).

Ownership reuses :func:`app.services.farms.get_farm`, the single definition of "this farmer's
farm" (another farmer's farm is a **404**, never 403). Every write therefore starts from a
farm the caller provably owns; the denormalised ``farmer_id`` on the row exists only so
reads can be scoped without a join.
"""

from __future__ import annotations

from datetime import date, datetime, UTC

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.activity import india_today
from app.core.config import settings
from app.core.soil import (
    normalise_nutrient,
    normalise_ph,
    normalise_unit,
    report_extension,
    validate_sample_date,
)
from app.models.soil import SoilHealthRecord
from app.models.user import User
from app.services import storage
from app.services.farms import get_farm


def _not_found() -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, detail="Soil test not found")


def _unprocessable(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=detail)


def create_test(
    db: Session,
    farmer: User,
    *,
    farm_id: int,
    sample_date: date,
    lab_name: str | None,
    reference: str | None,
    ph: object | None,
    nitrogen: object | None,
    nitrogen_unit: str | None,
    phosphorus: object | None,
    phosphorus_unit: str | None,
    potassium: object | None,
    potassium_unit: str | None,
    notes: str | None,
) -> SoilHealthRecord:
    """Add a soil test to one of the farmer's own farms (404 if not theirs)."""
    farm = get_farm(db, farm_id, farmer)

    try:
        validate_sample_date(sample_date, today=india_today())
        record = SoilHealthRecord(
            farm_id=farm.id,
            farmer_id=farmer.id,
            sample_date=sample_date,
            lab_name=lab_name,
            reference=reference,
            ph=normalise_ph(ph) if ph is not None else None,
            nitrogen=normalise_nutrient(nitrogen, "nitrogen") if nitrogen is not None else None,
            nitrogen_unit=normalise_unit(nitrogen_unit),
            phosphorus=normalise_nutrient(phosphorus, "phosphorus") if phosphorus is not None else None,
            phosphorus_unit=normalise_unit(phosphorus_unit),
            potassium=normalise_nutrient(potassium, "potassium") if potassium is not None else None,
            potassium_unit=normalise_unit(potassium_unit),
            notes=notes,
        )
    except ValueError as exc:
        raise _unprocessable(str(exc)) from exc

    db.add(record)
    db.flush()
    return record


def get_test(db: Session, test_id: int, farmer: User) -> SoilHealthRecord:
    record = db.get(SoilHealthRecord, test_id)
    if record is None or record.farmer_id != farmer.id:
        raise _not_found()
    return record


def list_tests(
    db: Session, farmer: User, *, farm_id: int | None = None
) -> list[SoilHealthRecord]:
    """The farmer's soil tests, newest sample first (so ``[0]`` is the latest)."""
    conditions = [SoilHealthRecord.farmer_id == farmer.id]
    if farm_id is not None:
        conditions.append(SoilHealthRecord.farm_id == farm_id)
    return list(
        db.scalars(
            select(SoilHealthRecord)
            .where(*conditions)
            .order_by(SoilHealthRecord.sample_date.desc(), SoilHealthRecord.id.desc())
        ).all()
    )


def latest_ids(db: Session, farmer: User) -> set[int]:
    """Ids of the newest test per farm (one query over the farmer's own records)."""
    ids: set[int] = set()
    seen: set[int] = set()
    for record in list_tests(db, farmer):
        if record.farm_id not in seen:
            seen.add(record.farm_id)
            ids.add(record.id)
    return ids


def farm_tests(db: Session, farmer: User, farm: object) -> list[SoilHealthRecord]:
    """All tests on one farm, newest first. The caller has already verified ownership."""
    return list(
        db.scalars(
            select(SoilHealthRecord)
            .where(
                SoilHealthRecord.farmer_id == farmer.id,
                SoilHealthRecord.farm_id == farm.id,  # type: ignore[attr-defined]
            )
            .order_by(SoilHealthRecord.sample_date.desc(), SoilHealthRecord.id.desc())
        ).all()
    )


# --- report attachment ------------------------------------------------------ #


def _too_large() -> HTTPException:
    mb = settings.soil_report_max_bytes / (1024 * 1024)
    return HTTPException(
        status.HTTP_413_CONTENT_TOO_LARGE,
        detail=f"The report is larger than the {mb:g} MB limit",
    )


def issue_upload(db: Session, farmer: User, test_id: int, mime_type: str) -> dict:
    """Sign an upload URL for a test the caller owns, or 404 if it is not theirs.

    Ownership is checked here, before any URL is issued, so a report path can only be
    obtained for a record the caller can already read.
    """
    record = get_test(db, test_id, farmer)
    try:
        extension = report_extension(mime_type)
    except ValueError as exc:
        raise _unprocessable(str(exc)) from exc
    storage.require_soil_report_storage()

    path = storage.build_soil_report_path(record.farm_id, record.id, extension)
    try:
        url = storage.create_signed_upload_url(path, bucket=settings.supabase_soil_bucket)
    except storage.StorageError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail=f"Storage error: {exc}") from exc
    return {
        "upload_url": url,
        "storage_path": path,
        "mime_type": mime_type.strip().lower(),
        "max_bytes": settings.soil_report_max_bytes,
        "expires_in": settings.video_upload_url_ttl_seconds,
    }


def attach_report(db: Session, farmer: User, test_id: int, storage_path: str) -> SoilHealthRecord:
    """Verify the uploaded object, then attach it to the record.

    The object must exist, be within the size limit, and its **bytes** must really be a
    PDF/JPEG/PNG — the declared type on the ticket is not trusted. The path must be the
    one this test could have produced, so a client cannot point at another file.
    """
    record = get_test(db, test_id, farmer)
    expected_prefix = f"soil/{record.farm_id}/{record.id}/"
    if not storage_path.startswith(expected_prefix) or ".." in storage_path:
        raise _unprocessable("storage_path does not belong to this soil test")

    storage.require_soil_report_storage()
    try:
        info = storage.object_info(storage_path, bucket=settings.supabase_soil_bucket)
    except storage.StorageError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail=f"Storage error: {exc}") from exc
    if info is None:
        raise _unprocessable("No uploaded report was found at that path; upload it first")

    size = info.get("size")
    if not isinstance(size, int) or size <= 0:
        raise _unprocessable("The uploaded report is empty")
    if size > settings.soil_report_max_bytes:
        # Make sure an oversized file cannot linger in the bucket.
        storage.delete_object(storage_path, bucket=settings.supabase_soil_bucket)
        raise _too_large()

    head = storage.read_object_head(storage_path, length=1024, bucket=settings.supabase_soil_bucket)
    ok, sniffed = storage.sniff_document(head)
    if not ok:
        storage.delete_object(storage_path, bucket=settings.supabase_soil_bucket)
        raise _unprocessable("That file is not a PDF, JPEG or PNG; upload the report again")

    # The extension was chosen from the declared type at ticket time; the bytes decide the
    # real type, so a mismatch is rejected rather than silently relabelled.
    declared = _declared_mime(storage_path)
    if declared is not None and declared != sniffed:
        storage.delete_object(storage_path, bucket=settings.supabase_soil_bucket)
        raise _unprocessable(
            f"The file does not match the type it was uploaded as ({declared}); upload it again"
        )

    previous = record.attachment_path
    record.attachment_path = storage_path
    record.attachment_mime = sniffed
    record.attachment_size = size
    record.attachment_uploaded_at = datetime.now(UTC)
    db.flush()
    # Replacing a report leaves no orphan behind.
    if previous and previous != storage_path:
        storage.delete_object(previous, bucket=settings.supabase_soil_bucket)
    return record


def _declared_mime(storage_path: str) -> str | None:
    """The MIME implied by the extension the server chose when signing the upload."""
    ext = storage_path.rsplit(".", 1)[-1].lower() if "." in storage_path else ""
    return {"pdf": "application/pdf", "jpg": "image/jpeg", "png": "image/png"}.get(ext)


def report_url(record: SoilHealthRecord) -> str | None:
    """A short-lived signed URL for the report, or ``None`` when there is none."""
    if not record.attachment_path:
        return None
    storage.require_soil_report_storage()
    try:
        return storage.create_signed_playback_url(
            record.attachment_path,
            expires_in=settings.soil_report_url_ttl_seconds,
            bucket=settings.supabase_soil_bucket,
        )
    except storage.StorageError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail=f"Storage error: {exc}") from exc


def remove_report(db: Session, farmer: User, test_id: int) -> SoilHealthRecord:
    """Detach and delete the report from storage (idempotent)."""
    record = get_test(db, test_id, farmer)
    if record.attachment_path:
        storage.delete_object(record.attachment_path, bucket=settings.supabase_soil_bucket)
    record.attachment_path = None
    record.attachment_mime = None
    record.attachment_size = None
    record.attachment_uploaded_at = None
    db.flush()
    return record


__all__ = ["create_test", "farm_tests", "get_test", "latest_ids", "list_tests"]
