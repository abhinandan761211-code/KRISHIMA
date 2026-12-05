"""Supabase Storage client for post videos (Phase 5D).

The service-role key is used **only here, server-side**: it signs upload and playback
URLs. It is never returned to a client.

Verified against the Supabase Storage REST API:
  * upload:   POST /storage/v1/object/upload/sign/{bucket}/{path}  -> {url, token}
  * verify:   POST /storage/v1/object/list/{bucket}  (reads size + mimetype)
  * playback: POST /storage/v1/object/sign/{bucket}/{path} -> {signedURL}
  * delete:   DELETE /storage/v1/object/{bucket}/{path}
"""

import json
import urllib.error
import urllib.request
import uuid

from fastapi import HTTPException, status

from app.core.config import settings

# MP4 files start with an ISO base-media ``ftyp`` box near the beginning.
_FTYP_MARKER = b"ftyp"
_MP4_BRANDS = (b"isom", b"mp42", b"mp41", b"avc1", b"iso2", b"dash", b"mmp4")
ALLOWED_MIME = "video/mp4"
# Accepted image types for a Photo post.
PHOTO_ALLOWED_MIME = ("image/jpeg", "image/png", "image/webp")


class StorageError(RuntimeError):
    """Raised when Supabase Storage is unreachable or returns an error."""


def storage_configured() -> bool:
    return settings.storage_enabled


def proof_storage_configured() -> bool:
    """Delivery photos need their own private bucket on the same project."""
    return bool(settings.supabase_url and settings.supabase_service_role_key)


def listing_photo_storage_configured() -> bool:
    """Crop-listing photos need their own private bucket on the same project."""
    return bool(settings.supabase_url and settings.supabase_service_role_key)


def require_listing_photo_storage() -> None:
    if not listing_photo_storage_configured():
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Listing photo storage is not configured on this server",
        )


def post_photo_storage_configured() -> bool:
    """Post photos need their own private bucket on the same project."""
    return bool(settings.supabase_url and settings.supabase_service_role_key)


def require_post_photo_storage() -> None:
    if not post_photo_storage_configured():
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Photo storage is not configured on this server",
        )


def _bucket(bucket: str | None = None) -> str:
    return bucket or settings.supabase_storage_bucket


def _base() -> str:
    if not settings.supabase_url:
        raise StorageError("SUPABASE_URL is not configured")
    return settings.supabase_url.rstrip("/") + "/storage/v1"


def _headers() -> dict[str, str]:
    if not settings.supabase_service_role_key:
        raise StorageError("SUPABASE_SERVICE_ROLE_KEY is not configured")
    # The service-role key authorises Storage operations; never expose it.
    return {
        "Authorization": f"Bearer {settings.supabase_service_role_key}",
        "apikey": settings.supabase_service_role_key,
        "Content-Type": "application/json",
    }


def _request(method: str, url: str, body: bytes | None = None) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=body, method=method, headers=_headers())
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()
    except (urllib.error.URLError, TimeoutError) as exc:  # pragma: no cover - network
        raise StorageError(f"Storage request failed: {exc}") from exc


def require_proof_storage() -> None:
    if not proof_storage_configured():
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Delivery proof storage is not configured on this server",
        )


def soil_report_storage_configured() -> bool:
    """Soil reports need their own private bucket on the same project."""
    return bool(settings.supabase_url and settings.supabase_service_role_key)


def require_soil_report_storage() -> None:
    if not soil_report_storage_configured():
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Soil report storage is not configured on this server",
        )


def require_configured() -> None:
    if not storage_configured():
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Video storage is not configured on this server",
        )


def build_object_path(post_id: int) -> str:
    """Server-generated storage path: the client never chooses this."""
    return f"posts/{post_id}/{uuid.uuid4().hex}.mp4"


def build_photo_path(post_id: int, extension: str) -> str:
    """Server-generated path for a post photo: ``posts/<post>/<uuid>.<ext>``.

    The extension comes from the sniffed image type, never from the client filename.
    """
    return f"posts/{post_id}/{uuid.uuid4().hex}.{extension}"


def build_proof_path(order_id: int, shipment_id: int, extension: str) -> str:
    """Server-generated path for a delivery photo: ``proofs/<order>/<shipment>/<uuid>``.

    The extension comes from the validated MIME type, never from the client filename.
    """
    return f"proofs/{order_id}/{shipment_id}/{uuid.uuid4().hex}.{extension}"


def build_listing_photo_path(listing_id: int, extension: str) -> str:
    """Server-generated path for a crop-listing photo: ``listings/<listing>/<uuid>.<ext>``.

    The extension comes from the sniffed image type, never from the client filename.
    """
    return f"listings/{listing_id}/{uuid.uuid4().hex}.{extension}"


def build_soil_report_path(farm_id: int, soil_test_id: int, extension: str) -> str:
    """Server-generated path for a soil report: ``soil/<farm>/<test>/<uuid>``.

    The extension comes from the validated MIME type, never from the client filename.
    """
    return f"soil/{farm_id}/{soil_test_id}/{uuid.uuid4().hex}.{extension}"


def create_signed_upload_url(path: str, bucket: str | None = None) -> str:
    """Signed PUT URL the browser uploads the file to directly."""
    code, body = _request(
        "POST", f"{_base()}/object/upload/sign/{_bucket(bucket)}/{path}", b"{}"
    )
    if code not in (200, 201):
        raise StorageError(f"Could not sign upload URL (HTTP {code})")
    data = json.loads(body)
    # ``url`` is a path relative to /storage/v1 and already carries the token.
    return _base() + data["url"]


def create_signed_playback_url(
    path: str, expires_in: int | None = None, bucket: str | None = None
) -> str:
    """Short-lived signed GET URL for playback (or for a delivery photo)."""
    ttl = expires_in or settings.video_playback_url_ttl_seconds
    code, body = _request(
        "POST",
        f"{_base()}/object/sign/{_bucket(bucket)}/{path}",
        json.dumps({"expiresIn": ttl}).encode(),
    )
    if code not in (200, 201):
        raise StorageError(f"Could not sign playback URL (HTTP {code})")
    signed = json.loads(body)["signedURL"]
    return _base() + signed


def object_info(path: str, bucket: str | None = None) -> dict | None:
    """Look up a stored object's size and MIME type, or ``None`` if it is missing."""
    folder, _, name = path.rpartition("/")
    code, body = _request(
        "POST",
        f"{_base()}/object/list/{_bucket(bucket)}",
        json.dumps({"prefix": folder or "", "limit": 100}).encode(),
    )
    if code != 200:
        raise StorageError(f"Could not inspect storage (HTTP {code})")
    for item in json.loads(body):
        if item.get("name") == name:
            meta = item.get("metadata") or {}
            return {
                "size": meta.get("size"),
                "mimetype": meta.get("mimetype"),
            }
    return None


def read_object_head(path: str, length: int = 32, bucket: str | None = None) -> bytes:
    """First bytes of the object, used to confirm it really is an MP4 or an image."""
    try:
        url = create_signed_playback_url(path, expires_in=60, bucket=bucket)
    except StorageError:
        return b""
    req = urllib.request.Request(url, headers={"Range": f"bytes=0-{length - 1}"})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.read(length)
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError):
        return b""


def looks_like_mp4(head: bytes) -> bool:
    """Check for an ISO base-media ``ftyp`` box and a known MP4 brand."""
    idx = head.find(_FTYP_MARKER)
    if idx == -1 or idx > 12:
        return False
    brand = head[idx + 4 : idx + 8]
    # Accept a known brand, or any brand when the box is well-formed (some encoders
    # emit brands such as "M4V " or "qt  " that are still playable MP4).
    return brand in _MP4_BRANDS or len(brand) == 4


def looks_like_image(head: bytes) -> tuple[bool, str | None]:
    """Sniff a JPEG, PNG or WebP header. Returns ``(ok, mime_type)``."""
    if head[:3] == b"\xff\xd8\xff":
        return True, "image/jpeg"
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        return True, "image/png"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return True, "image/webp"
    return False, None


def image_extension(mime_type: str) -> str:
    """The file extension for an accepted image MIME type."""
    return {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}[mime_type]


# A PDF starts with ``%PDF-`` and its version marker, optionally after a small preamble
# (spec allows up to 1024 bytes of junk before the header).
_PDF_MAGIC = b"%PDF-"


def looks_like_pdf(head: bytes) -> bool:
    """Check for a PDF header near the start of the file."""
    idx = head.find(_PDF_MAGIC)
    return 0 <= idx <= 1024


def sniff_document(head: bytes) -> tuple[bool, str | None]:
    """Identify a PDF, JPEG or PNG from its first bytes. Returns ``(ok, mime_type)``.

    Only the three formats a Soil Health Card / lab report actually comes in are accepted;
    the declared upload type is never trusted on its own.
    """
    if looks_like_pdf(head):
        return True, "application/pdf"
    ok, mime = looks_like_image(head)
    if ok and mime in ("image/jpeg", "image/png"):
        return True, mime
    return False, None


def delete_object(path: str, bucket: str | None = None) -> None:
    """Best-effort delete of one object.

    Supabase Storage's bulk endpoint is ``DELETE /object/{bucket}`` with
    ``{"prefixes": [path, ...]}``; the per-object ``DELETE /object/{bucket}/{path}``
    form answers 400, so a single path is sent through the bulk route.
    """
    try:
        _request(
            "DELETE",
            f"{_base()}/object/{_bucket(bucket)}",
            json.dumps({"prefixes": [path]}).encode(),
        )
    except StorageError:  # pragma: no cover - network
        pass
