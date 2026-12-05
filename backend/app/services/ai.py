"""AI voice-to-listing provider (Phase 6A).

Two steps, both behind a small interface so tests can inject a fake:

1. **Transcribe** the clip to Hindi/Hinglish text.
2. **Extract** structured listing fields from that text.

The default implementation speaks the OpenAI-compatible HTTP API (``/audio/
transcriptions`` and ``/chat/completions``), which also covers OpenAI-compatible
gateways via ``AI_API_BASE_URL``. Provider credentials stay in backend settings and are
never returned to a client.

Only **suggestions** come out of here: the Farmer reviews them in the existing listing
form and publishing goes through the normal listing endpoint.
"""

import io
import json
import shutil
import tempfile
import urllib.error
import urllib.request
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator, Protocol

from app.core.config import settings

# Fields the extraction step must consider.
EXTRACTED_FIELDS = ("crop", "grade", "quantity", "unit", "price", "price_unit", "district", "pickup_date")

_SYSTEM_PROMPT = """You extract crop-listing details from a farmer's Hindi or Hinglish \
speech transcript. Reply with ONLY a JSON object using these keys:

  crop        crop name as spoken (Hindi or English), or null
  grade       "A", "B", "C", or null
  quantity    number as spoken (e.g. 20), or null
  unit        "quintal" or "kg" (as spoken), or null
  price       number as spoken (e.g. 2400), or null
  price_unit  "quintal" or "kg" for the price, or null
  district    district name as spoken, or null
  pickup_date ISO date YYYY-MM-DD if the farmer said an explicit date, otherwise null
  ambiguous   list of field names that are unclear or missing (e.g. ["price_unit"])
  notes       short explanation of any ambiguity, in English

Rules:
- Do not invent values. Use null when the farmer did not state something.
- If the price unit is not explicitly stated, set price_unit to null and list
  "price_unit" in ambiguous.
- Relative dates like "kal" or "agle hafte" are ambiguous: use null and list
  "pickup_date" in ambiguous; only emit an ISO date when a specific date was said.
- Translate crop and district names to their English/common name where possible.
"""


class AIProviderError(RuntimeError):
    """Provider failed (timeout, HTTP error, unparseable response)."""


@dataclass
class Extraction:
    crop: str | None = None
    grade: str | None = None
    quantity: Any = None
    unit: str | None = None
    price: Any = None
    price_unit: str | None = None
    district: str | None = None
    pickup_date: str | None = None
    ambiguous: list[str] = field(default_factory=list)
    notes: str | None = None


@dataclass
class ProviderResult:
    transcript: str
    extraction: Extraction
    provider: str


class AIProvider(Protocol):
    name: str

    def draft_from_audio(
        self, audio_path: Path, *, mime_type: str, language: str = "hi"
    ) -> ProviderResult: ...


# --- helpers ----------------------------------------------------------------


@contextmanager
def temporary_audio(data: bytes, suffix: str = ".bin") -> Iterator[Path]:
    """Write the clip to a private temp dir and always remove it afterwards.

    Audio is never written into the repository or a shared directory, and the file is
    deleted even when the provider raises.
    """
    directory = Path(tempfile.mkdtemp(prefix="krishima-voice-"))
    path = directory / f"{uuid.uuid4().hex}{suffix}"
    try:
        path.write_bytes(data)
        yield path
    finally:
        shutil.rmtree(directory, ignore_errors=True)


def _multipart(fields: dict[str, str], file_name: str, file_bytes: bytes, file_type: str) -> tuple[bytes, str]:
    boundary = f"----krishima{uuid.uuid4().hex}"
    buf = io.BytesIO()
    for key, value in fields.items():
        buf.write(f"--{boundary}\r\n".encode())
        buf.write(f'Content-Disposition: form-data; name="{key}"\r\n\r\n'.encode())
        buf.write(f"{value}\r\n".encode())
    buf.write(f"--{boundary}\r\n".encode())
    buf.write(
        f'Content-Disposition: form-data; name="file"; filename="{file_name}"\r\n'.encode()
    )
    buf.write(f"Content-Type: {file_type}\r\n\r\n".encode())
    buf.write(file_bytes)
    buf.write(f"\r\n--{boundary}--\r\n".encode())
    return buf.getvalue(), f"multipart/form-data; boundary={boundary}"


def _sniff_name(data: bytes) -> tuple[str, str]:
    """File name + mime for the provider, derived from the bytes."""
    from app.core.audio import _sniff

    sniffed = _sniff(data)
    if sniffed is None:  # pragma: no cover - validated before this point
        return "audio.bin", "application/octet-stream"
    container, mime = sniffed
    return f"audio.{container}", mime


# --- default provider -------------------------------------------------------


class OpenAICompatibleProvider:
    """Transcribe + extract via an OpenAI-compatible HTTP API."""

    name = "openai-compatible"

    def __init__(self, api_key: str, base_url: str, transcribe_model: str, extract_model: str):
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.transcribe_model = transcribe_model
        self.extract_model = extract_model

    def _post(self, path: str, body: bytes, content_type: str) -> dict:
        req = urllib.request.Request(f"{self.base_url}{path}", data=body, method="POST")
        req.add_header("Authorization", f"Bearer {self.api_key}")
        req.add_header("Content-Type", content_type)
        try:
            with urllib.request.urlopen(req, timeout=settings.ai_timeout_seconds) as resp:
                return json.loads(resp.read())
        except urllib.error.HTTPError as exc:
            detail = exc.read()[:300]
            raise AIProviderError(f"AI provider returned HTTP {exc.code}: {detail!r}") from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            raise AIProviderError("The AI provider timed out or is unreachable") from exc
        except json.JSONDecodeError as exc:
            raise AIProviderError("The AI provider returned an unreadable response") from exc

    def transcribe(self, audio: bytes) -> str:
        file_name, file_type = _sniff_name(audio)
        body, ctype = _multipart(
            {"model": self.transcribe_model, "language": "hi", "response_format": "json"},
            file_name,
            audio,
            file_type,
        )
        data = self._post("/audio/transcriptions", body, ctype)
        text = (data.get("text") or "").strip()
        if not text:
            raise AIProviderError("The transcript came back empty; please record again")
        return text

    def extract(self, transcript: str) -> Extraction:
        payload = {
            "model": self.extract_model,
            "temperature": 0,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": _SYSTEM_PROMPT},
                {"role": "user", "content": transcript},
            ],
        }
        body = json.dumps(payload).encode()
        data = self._post("/chat/completions", body, "application/json")
        try:
            content = data["choices"][0]["message"]["content"]
            parsed = json.loads(content)
        except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
            raise AIProviderError("The AI provider returned an unexpected extraction") from exc
        return Extraction(
            crop=parsed.get("crop"),
            grade=parsed.get("grade"),
            quantity=parsed.get("quantity"),
            unit=parsed.get("unit"),
            price=parsed.get("price"),
            price_unit=parsed.get("price_unit"),
            district=parsed.get("district"),
            pickup_date=parsed.get("pickup_date"),
            ambiguous=[a for a in (parsed.get("ambiguous") or []) if isinstance(a, str)],
            notes=parsed.get("notes"),
        )

    def draft_from_audio(self, audio_path: Path, *, mime_type: str, language: str = "hi") -> ProviderResult:
        audio = audio_path.read_bytes()
        transcript = self.transcribe(audio)
        extraction = self.extract(transcript)
        return ProviderResult(transcript=transcript, extraction=extraction, provider=self.name)


# --- selection --------------------------------------------------------------

_provider_override: AIProvider | None = None


def set_provider(provider: AIProvider | None) -> None:
    """Inject a provider (used by tests)."""
    global _provider_override
    _provider_override = provider


def get_provider() -> AIProvider | None:
    if _provider_override is not None:
        return _provider_override
    if not settings.ai_enabled:
        return None
    base_url = settings.ai_api_base_url or "https://api.openai.com/v1"
    return OpenAICompatibleProvider(
        api_key=settings.ai_api_key or "",
        base_url=base_url,
        transcribe_model=settings.ai_transcribe_model,
        extract_model=settings.ai_extract_model,
    )
