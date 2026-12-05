"""Crop-listing photo uploads and signed reads (Sell My Crops).

The photo bytes never pass through this API. The browser uploads directly to a **private**
Supabase Storage bucket with a short-lived signed URL for a **server-chosen** path; the
farmer then tells the API that the upload finished, and the server verifies the object
(size and real image type) before recording it. Readers get a short-lived signed URL back.

This mirrors the post-photo flow (``app.services.posts``) and the delivery-proof flow
(``app.services.delivery_ops``), so there is one storage pattern in the app, not three.
"""

from __future__ import annotations

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.crop_listing import CropListing
from app.models.listing_photo import ListingPhoto
from app.models.user import User
from app.services import storage

MAX_PHOTOS_PER_LISTING = 6


def _not_found(what: str = "Listing") -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, detail=f"{what} not found")


def _conflict(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, detail=detail)


def owned_listing(db: Session, farmer: User, listing_id: int) -> CropListing:
    """The farmer's own listing, or 404 — another farmer's id is never confirmed."""
    listing = db.get(CropListing, listing_id)
    if listing is None or listing.farmer_id != farmer.id:
        raise _not_found()
    return listing


def get_listing_or_404_visible(db: Session, user: User, listing_id: int) -> CropListing:
    """Photos follow the listing's own visibility: active for anyone, closed only for the owner."""
    listing = db.get(CropListing, listing_id)
    if listing is None:
        raise _not_found()
    if listing.status != "active" and listing.farmer_id != user.id:
        raise _not_found()
    return listing


def photo_count(db: Session, listing_id: int) -> int:
    return int(
        db.scalar(
            select(func.count()).select_from(ListingPhoto).where(
                ListingPhoto.listing_id == listing_id
            )
        )
        or 0
    )


def list_photos(db: Session, listing_id: int) -> list[ListingPhoto]:
    return list(
        db.scalars(
            select(ListingPhoto)
            .where(ListingPhoto.listing_id == listing_id)
            .order_by(ListingPhoto.position.asc(), ListingPhoto.id.asc())
        ).all()
    )


def photo_url(photo: ListingPhoto) -> str | None:
    """A short-lived signed GET URL for the photo, or ``None`` if storage is unconfigured."""
    if not storage.listing_photo_storage_configured():
        return None
    try:
        return storage.create_signed_playback_url(
            photo.storage_path,
            expires_in=settings.listing_photo_url_ttl_seconds,
            bucket=settings.supabase_listing_photo_bucket,
        )
    except storage.StorageError:
        return None


def upload_ticket(
    db: Session, farmer: User, *, listing_id: int, mime_type: str
) -> tuple[str, str, str]:
    """Signed upload URL for a new listing photo. Returns ``(upload_url, path, mime)``."""
    listing = owned_listing(db, farmer, listing_id)
    if listing.status != "active":
        raise _conflict("A closed listing cannot take new photos")

    mime = (mime_type or "").lower()
    if mime not in storage.PHOTO_ALLOWED_MIME:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Unsupported image type {mime!r}; use JPEG, PNG or WebP",
        )
    if photo_count(db, listing_id) >= MAX_PHOTOS_PER_LISTING:
        raise _conflict(
            f"A listing may have at most {MAX_PHOTOS_PER_LISTING} photos"
        )

    storage.require_listing_photo_storage()
    path = storage.build_listing_photo_path(listing.id, storage.image_extension(mime))
    try:
        upload_url = storage.create_signed_upload_url(
            path, bucket=settings.supabase_listing_photo_bucket
        )
    except storage.StorageError as exc:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, detail=f"Storage error: {exc}"
        ) from exc
    return upload_url, path, mime


def verify_photo(storage_path: str) -> tuple[str, int]:
    """Confirm the stored object is a real, small image. Returns ``(mime_type, size)``."""
    bucket = settings.supabase_listing_photo_bucket
    info = storage.object_info(storage_path, bucket=bucket)
    if info is None or not info.get("size"):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="No uploaded photo was found; upload the image before attaching it",
        )
    size = int(info["size"])
    if size > settings.listing_photo_max_bytes:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                f"The photo is {size / (1024 * 1024):.1f} MB, above the "
                f"{settings.listing_photo_max_bytes / (1024 * 1024):.0f} MB limit"
            ),
        )
    head = storage.read_object_head(storage_path, length=16, bucket=bucket)
    ok, sniffed = storage.looks_like_image(head)
    mime = (info.get("mimetype") or sniffed or "").lower()
    if not ok or mime not in storage.PHOTO_ALLOWED_MIME:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="The uploaded file is not a JPEG, PNG or WebP image",
        )
    return mime, size


def attach_photo(
    db: Session, farmer: User, *, listing_id: int, storage_path: str
) -> tuple[ListingPhoto, bool]:
    """Record a verified upload. Idempotent: attaching the same path twice is a retry."""
    listing = owned_listing(db, farmer, listing_id)
    if listing.status != "active":
        raise _conflict("A closed listing cannot take new photos")

    # The path must be one this listing's upload ticket could have produced. The client
    # cannot point a photo at an arbitrary object.
    if not storage_path.startswith(f"listings/{listing.id}/") or ".." in storage_path:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="storage_path does not belong to this listing",
        )

    existing = db.scalars(
        select(ListingPhoto).where(
            ListingPhoto.listing_id == listing.id,
            ListingPhoto.storage_path == storage_path,
        )
    ).first()
    if existing is not None:
        return existing, False

    if photo_count(db, listing.id) >= MAX_PHOTOS_PER_LISTING:
        raise _conflict(f"A listing may have at most {MAX_PHOTOS_PER_LISTING} photos")

    storage.require_listing_photo_storage()
    try:
        mime_type, size = verify_photo(storage_path)
    except storage.StorageError as exc:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, detail=f"Storage error: {exc}"
        ) from exc

    last_position = db.scalar(
        select(func.coalesce(func.max(ListingPhoto.position), -1)).where(
            ListingPhoto.listing_id == listing.id
        )
    )
    next_position = int(last_position if last_position is not None else -1) + 1
    photo = ListingPhoto(
        listing_id=listing.id,
        storage_path=storage_path,
        mime_type=mime_type,
        size_bytes=size,
        position=next_position,
    )
    db.add(photo)
    db.flush()
    return photo, True


def delete_photo(db: Session, farmer: User, *, listing_id: int, photo_id: int) -> None:
    """Remove one photo the farmer owns. The stored object is deleted best-effort."""
    listing = owned_listing(db, farmer, listing_id)
    photo = db.get(ListingPhoto, photo_id)
    if photo is None or photo.listing_id != listing.id:
        raise _not_found("Photo")
    path = photo.storage_path
    db.delete(photo)
    db.flush()
    storage.delete_object(path, bucket=settings.supabase_listing_photo_bucket)
