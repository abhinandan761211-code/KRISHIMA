"""Crop-listing photos (Sell My Crops).

| Method | Path | Who |
| --- | --- | --- |
| `POST`   | `/listings/{id}/photos/upload-url` | owning farmer — signed upload URL |
| `POST`   | `/listings/{id}/photos`            | owning farmer — attach a finished upload |
| `GET`    | `/listings/{id}/photos`            | any signed-in account — signed read URLs |
| `DELETE` | `/listings/{id}/photos/{photo_id}` | owning farmer |

Photos are private: bytes go browser → Supabase Storage with a signed URL for a
**server-chosen** path; readers get short-lived signed links. The listing owner's upload is
verified server-side (size and real image type) before the row is recorded.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Response, status

from app.api.deps import CurrentUser, DbSession, require_roles
from app.core.config import settings
from app.core.roles import Role
from app.models.user import User
from app.schemas.listing_offer import (
    ListingPhotoRead,
    PhotoAttachRequest,
    PhotoUploadRequest,
    PhotoUploadTicket,
)
from app.services import listing_photos as service

router = APIRouter(prefix="/listings", tags=["listings"])

FarmerUser = Annotated[User, Depends(require_roles(Role.FARMER))]


def _photo_read(photo, url: str | None) -> ListingPhotoRead:
    return ListingPhotoRead(
        id=photo.id,
        listing_id=photo.listing_id,
        position=photo.position,
        mime_type=photo.mime_type,
        size_bytes=photo.size_bytes,
        created_at=photo.created_at,
        url=url,
        expires_in=settings.listing_photo_url_ttl_seconds if url else None,
    )


@router.post(
    "/{listing_id}/photos/upload-url",
    response_model=PhotoUploadTicket,
    summary="Signed upload URL for a crop photo (owning farmer)",
    responses={
        403: {"description": "Account lacks the farmer role"},
        404: {"description": "Listing not found, or not yours"},
        409: {"description": "Listing is closed, or already has the maximum number of photos"},
        422: {"description": "Unsupported image type"},
        503: {"description": "Listing photo storage is not configured"},
    },
)
def photo_upload_url(
    listing_id: int, payload: PhotoUploadRequest, farmer: FarmerUser, db: DbSession
) -> PhotoUploadTicket:
    upload_url, path, mime = service.upload_ticket(
        db, farmer, listing_id=listing_id, mime_type=payload.mime_type
    )
    return PhotoUploadTicket(
        upload_url=upload_url,
        storage_path=path,
        expires_in=settings.video_upload_url_ttl_seconds,
        max_bytes=settings.listing_photo_max_bytes,
        mime_type=mime,
    )


@router.post(
    "/{listing_id}/photos",
    response_model=ListingPhotoRead,
    status_code=status.HTTP_201_CREATED,
    summary="Record a finished crop-photo upload (owning farmer)",
    responses={
        200: {"description": "Retry — the photo is already attached"},
        404: {"description": "Listing not found, or not yours"},
        409: {"description": "Listing is closed, or already has the maximum number of photos"},
        422: {"description": "No uploaded photo, or it is not a JPEG/PNG/WebP image"},
        503: {"description": "Listing photo storage is not configured"},
    },
)
def attach_photo(
    listing_id: int,
    payload: PhotoAttachRequest,
    farmer: FarmerUser,
    db: DbSession,
    response: Response,
) -> ListingPhotoRead:
    photo, created = service.attach_photo(
        db, farmer, listing_id=listing_id, storage_path=payload.storage_path
    )
    db.commit()
    db.refresh(photo)
    if not created:
        response.status_code = status.HTTP_200_OK
    return _photo_read(photo, service.photo_url(photo))


@router.get(
    "/{listing_id}/photos",
    response_model=list[ListingPhotoRead],
    summary="Photos of a listing, oldest first, with signed read URLs",
    responses={404: {"description": "Listing not found, closed, or not visible to the caller"}},
)
def list_photos(listing_id: int, current_user: CurrentUser, db: DbSession) -> list[ListingPhotoRead]:
    listing = service.get_listing_or_404_visible(db, current_user, listing_id)
    photos = service.list_photos(db, listing.id)
    return [_photo_read(p, service.photo_url(p)) for p in photos]


@router.delete(
    "/{listing_id}/photos/{photo_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove one of your listing's photos (owning farmer)",
    responses={404: {"description": "Listing or photo not found, or not yours"}},
)
def delete_photo(
    listing_id: int, photo_id: int, farmer: FarmerUser, db: DbSession
) -> Response:
    service.delete_photo(db, farmer, listing_id=listing_id, photo_id=photo_id)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


__all__ = ["router"]
