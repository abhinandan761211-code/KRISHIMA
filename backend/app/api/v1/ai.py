"""Hindi voice-to-listing draft (Phase 6A).

``POST /api/v1/ai/listing-draft`` accepts a short audio recording (60 s / 10 MB by
default) from a **Farmer**, transcribes it, extracts structured fields, and returns
validated **suggestions**.

It never writes a listing: publishing remains ``POST /api/v1/listings`` after the Farmer
reviews the prefilled form. The uploaded audio is written to a private temp directory and
removed after processing, including on provider failure.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status

from app.api.deps import CurrentUser, require_roles
from app.core.audio import AudioError, AudioInfo, inspect_audio
from app.core.config import settings
from app.core.roles import Role
from app.models.user import User
from app.schemas.voice import VoiceDraftResponse, VoiceDraftSuggestion
from app.services import ai
from app.services.voice_draft import normalize_extraction

router = APIRouter(prefix="/ai", tags=["ai"])

FarmerUser = Annotated[User, Depends(require_roles(Role.FARMER))]

_SUFFIX = {
    "wav": ".wav",
    "mp3": ".mp3",
    "ogg": ".ogg",
    "webm": ".webm",
    "mp4": ".m4a",
    "flac": ".flac",
    "aac": ".aac",
}


@router.post(
    "/listing-draft",
    response_model=VoiceDraftResponse,
    summary="Turn a Hindi/Hinglish voice recording into listing suggestions (farmers)",
    responses={
        403: {"description": "Account lacks the farmer role"},
        413: {"description": "Recording exceeds the size or duration limit"},
        415: {"description": "Unsupported or unreadable audio"},
        503: {"description": "The AI provider is not configured"},
        504: {"description": "The AI provider timed out or failed"},
    },
)
async def listing_draft(
    farmer: FarmerUser,
    audio: Annotated[UploadFile, File(description="Short Hindi/Hinglish recording")],
) -> VoiceDraftResponse:
    # Read at most one byte over the limit, so an oversized upload is rejected without
    # buffering the whole file in memory.
    payload = await audio.read(settings.voice_max_bytes + 1)

    try:
        info: AudioInfo = inspect_audio(
            payload,
            max_bytes=settings.voice_max_bytes,
            max_seconds=settings.voice_max_seconds,
            declared_type=audio.content_type,
        )
    except AudioError as exc:
        # ``too_large`` covers both the byte limit and the duration limit.
        code = (
            status.HTTP_413_CONTENT_TOO_LARGE
            if exc.too_large
            else status.HTTP_415_UNSUPPORTED_MEDIA_TYPE
        )
        raise HTTPException(code, detail=str(exc)) from exc

    provider = ai.get_provider()
    if provider is None:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "Voice drafts are not configured on this server. "
                "You can still fill the listing form manually."
            ),
        )

    # The clip lives only in a private temp dir and is deleted in the context manager's
    # ``finally`` — whether the provider succeeds, errors, or times out.
    with ai.temporary_audio(payload, suffix=_SUFFIX.get(info.container, ".bin")) as path:
        try:
            result = provider.draft_from_audio(path, mime_type=info.mime_type, language="hi")
        except ai.AIProviderError as exc:
            detail = str(exc)
            code = (
                status.HTTP_504_GATEWAY_TIMEOUT
                if "timed out" in detail.lower() or "unreachable" in detail.lower()
                else status.HTTP_502_BAD_GATEWAY
            )
            raise HTTPException(
                code,
                detail=(
                    f"Voice transcription failed: {detail}. "
                    "You can still fill the listing form manually."
                ),
            ) from exc

    extracted = result.extraction
    normalized = normalize_extraction(
        crop=extracted.crop,
        grade=extracted.grade,
        quantity=extracted.quantity,
        unit=extracted.unit,
        price=extracted.price,
        price_unit=extracted.price_unit,
        district=extracted.district,
        pickup_date=extracted.pickup_date,
        provider_ambiguous=extracted.ambiguous,
        provider_notes=extracted.notes,
    )

    return VoiceDraftResponse(
        transcript=result.transcript,
        provider=result.provider,
        language="hi",
        suggestions=VoiceDraftSuggestion(
            crop=normalized.crop,
            grade=normalized.grade,
            quantity=normalized.quantity,
            unit=normalized.unit,
            quantity_kg=normalized.quantity_kg,
            price_per_kg=normalized.price_per_kg,
            price_entered=normalized.price_entered,
            price_entered_unit=normalized.price_entered_unit,
            district=normalized.district,
            pickup_date=normalized.pickup_date,
        ),
        missing=normalized.missing,
        ambiguous=normalized.ambiguous,
        notes=normalized.notes,
        audio={
            "mime_type": info.mime_type,
            "duration_seconds": info.duration_seconds,
            "size_bytes": float(info.size_bytes),
        },
    )
