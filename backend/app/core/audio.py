"""Audio validation for voice-to-listing drafts (Phase 6A).

Audio is validated **before** it is sent to any AI provider: size, container format,
and a sanity check that the payload actually decodes as audio. Parsing is done in pure
Python so the API has no binary dependencies.

Supported containers: WAV, MP3, OGG/Opus, WebM, MP4/M4A, and FLAC — which covers what
browsers' MediaRecorder produces on iOS (mp4/aac), Android and desktop (webm/opus), plus
files a farmer might upload from their phone.
"""

import struct
from dataclasses import dataclass


class AudioError(ValueError):
    """The upload is not usable audio; the message is safe to show a user.

    ``too_large`` distinguishes a limit breach (HTTP 413) from an unsupported or
    corrupt file (HTTP 415), so the API can return the right status.
    """

    def __init__(self, message: str, *, too_large: bool = False) -> None:
        super().__init__(message)
        self.too_large = too_large


@dataclass(frozen=True)
class AudioInfo:
    mime_type: str
    container: str
    duration_seconds: float | None
    size_bytes: int


def _sniff(data: bytes) -> tuple[str, str] | None:
    """Return ``(container, mime_type)`` from magic bytes, or ``None``."""
    if len(data) < 12:
        return None
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return "wav", "audio/wav"
    if data[:4] == b"OggS":
        return "ogg", "audio/ogg"
    if data[:4] == b"fLaC":
        return "flac", "audio/flac"
    if data[4:8] == b"ftyp":
        # ISO base media: .m4a / .mp4 audio
        return "mp4", "audio/mp4"
    if data[:4] == b"\x1a\x45\xdf\xa3":
        return "webm", "audio/webm"
    # MP3: ID3 tag, or a frame sync (0xFFEx / 0xFFFx)
    if data[:3] == b"ID3":
        return "mp3", "audio/mpeg"
    if data[0] == 0xFF and (data[1] & 0xE0) == 0xE0:
        return "mp3", "audio/mpeg"
    # ADTS AAC
    if data[0] == 0xFF and (data[1] & 0xF0) == 0xF0:
        return "aac", "audio/aac"
    return None


def _wav_duration(data: bytes) -> float | None:
    """Walk the RIFF chunks to find ``fmt `` and ``data``."""
    if len(data) < 44:
        return None
    pos = 12
    byte_rate = None
    data_size = None
    while pos + 8 <= len(data):
        chunk_id = data[pos : pos + 4]
        (chunk_size,) = struct.unpack("<I", data[pos + 4 : pos + 8])
        body = pos + 8
        if chunk_id == b"fmt " and chunk_size >= 16:
            (byte_rate,) = struct.unpack("<I", data[body + 8 : body + 12])
        elif chunk_id == b"data":
            data_size = min(chunk_size, max(0, len(data) - body))
            break
        pos = body + chunk_size + (chunk_size & 1)
    if byte_rate and data_size:
        return data_size / byte_rate
    return None


def _mp3_duration(data: bytes) -> float | None:
    """Estimate duration from the first MPEG frame header (CBR assumption)."""
    bitrates = {
        # (version_id, layer_index) -> kbps table index 1..14
        (3, 1): [0, 32, 64, 96, 128, 160, 192, 224, 256, 288, 320, 352, 384, 416, 448],
        (3, 2): [0, 32, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 384],
        (3, 3): [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320],
        (2, 1): [0, 32, 48, 56, 64, 80, 96, 112, 128, 144, 160, 176, 192, 224, 256],
        (2, 2): [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160],
        (2, 3): [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160],
    }
    sample_rates = {3: [44100, 48000, 32000], 2: [22050, 24000, 16000], 0: [11025, 12000, 8000]}

    # Skip an ID3v2 tag if present.
    pos = 0
    if data[:3] == b"ID3" and len(data) >= 10:
        size = (data[6] << 21) | (data[7] << 14) | (data[8] << 7) | data[9]
        pos = 10 + size

    # Find a frame sync.
    while pos + 4 < len(data):
        if data[pos] == 0xFF and (data[pos + 1] & 0xE0) == 0xE0:
            break
        pos += 1
    if pos + 4 >= len(data):
        return None

    h = data[pos : pos + 4]
    version_bits = (h[1] >> 3) & 0x03  # 3=MPEG1, 2=MPEG2, 0=MPEG2.5
    layer_bits = (h[1] >> 1) & 0x03  # 3=Layer I, 2=Layer II, 1=Layer III
    bitrate_idx = (h[2] >> 4) & 0x0F
    rate_idx = (h[2] >> 2) & 0x03
    padding = (h[2] >> 1) & 0x01

    version = 3 if version_bits == 3 else 2
    layer = {3: 1, 2: 2, 1: 3}.get(layer_bits, 3)
    if not (1 <= bitrate_idx <= 14) or rate_idx == 3:
        return None
    kbps = bitrates.get((version, layer), [0] * 15)[bitrate_idx]
    sample_rate = sample_rates.get(version if version_bits != 0 else 0, [44100] * 3)[rate_idx]
    if kbps == 0 or sample_rate == 0:
        return None

    frame_len = int((144 if layer == 3 else 144) * kbps * 1000 / sample_rate) + padding
    audio_bytes = max(0, len(data) - pos)
    if frame_len <= 0:
        return None
    return audio_bytes / (kbps * 1000 / 8)


def inspect_audio(data: bytes, *, max_bytes: int, max_seconds: int, declared_type: str | None = None) -> AudioInfo:
    """Validate an uploaded clip and return its format and (if known) duration.

    Raises ``AudioError`` with a user-safe message when the file is unusable.
    """
    if not data:
        raise AudioError("The recording is empty. Please record again.")
    if len(data) > max_bytes:
        limit_mb = max_bytes / (1024 * 1024)
        actual_mb = len(data) / (1024 * 1024)
        raise AudioError(
            f"The recording is {actual_mb:.1f} MB, which exceeds the {limit_mb:.0f} MB limit. "
            "Please record a shorter clip.",
            too_large=True,
        )

    sniffed = _sniff(data)
    if sniffed is None:
        raise AudioError(
            "That file is not a supported audio recording. "
            "Use WAV, MP3, M4A, OGG, WebM, or AAC."
        )
    container, mime_type = sniffed

    # A declared type that contradicts the bytes is a red flag (e.g. a text file
    # renamed to .mp3).
    if declared_type and declared_type not in (mime_type, "application/octet-stream"):
        # Browsers often report "audio/webm;codecs=opus"; compare the base type.
        base = declared_type.split(";")[0].strip().lower()
        compatible = {
            "audio/wav": {"audio/wav", "audio/x-wav", "audio/wave"},
            "audio/mpeg": {"audio/mpeg", "audio/mp3"},
        }.get(mime_type, {mime_type})
        if base not in compatible:
            raise AudioError(
                f"The file says it is {base!r} but contains {mime_type} audio. "
                "Please upload a supported recording."
            )

    duration: float | None = None
    if container == "wav":
        duration = _wav_duration(data)
    elif container == "mp3":
        duration = _mp3_duration(data)

    if duration is not None and duration > max_seconds + 0.5:
        raise AudioError(
            f"The recording is {duration:.0f} seconds long; the limit is "
            f"{max_seconds} seconds. Please record a shorter clip.",
            too_large=True,
        )

    if container in ("wav", "mp3") and (duration is None or duration <= 0):
        raise AudioError("The audio file is corrupt or silent. Please record again.")

    return AudioInfo(
        mime_type=mime_type,
        container=container,
        duration_seconds=duration,
        size_bytes=len(data),
    )
