"""Soil health record rules (Phase 16).

A **soil test** is one lab result for one farm. Farmers usually have a Soil Health Card or
a lab report in hand, and those reports differ: some list every nutrient, some only pH.
So every nutrient value is optional — a **partial report** is valid — and each value keeps
the **unit printed on the report** (``kg/ha``, ``ppm``, ``%`` …), because converting
between them would silently change what the lab said.

pH is the one field with a fixed range: a soil pH outside :data:`PH_MIN`–:data:`PH_MAX`
is a data-entry mistake, not an unusual soil, so it is rejected.
"""

from datetime import date
from decimal import Decimal, InvalidOperation

# Agronomically meaningful soil pH range. Anything outside this is a typo, not a soil.
PH_MIN = Decimal("0")
PH_MAX = Decimal("14")

# Free-text nutrient units are short labels ("kg/ha", "ppm", "%"), not prose.
UNIT_MAX_LENGTH = 24
LAB_NAME_MAX_LENGTH = 160
REFERENCE_MAX_LENGTH = 120
NOTES_MAX_LENGTH = 1000


def normalise_ph(value: object) -> Decimal:
    """Parse a pH in ``[0, 14]`` with at most 2 decimals. Raises ``ValueError``."""
    try:
        ph = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("pH must be a number") from exc
    if ph < PH_MIN or ph > PH_MAX:
        raise ValueError(f"pH must be between {PH_MIN} and {PH_MAX}")
    if ph.as_tuple().exponent < -2:  # type: ignore[operator]
        raise ValueError("pH supports at most 2 decimal places")
    return ph


def normalise_nutrient(value: object, label: str) -> Decimal:
    """Parse a non-negative nutrient value. Raises ``ValueError``."""
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"{label} must be a number") from exc
    if amount < 0:
        raise ValueError(f"{label} cannot be negative")
    # 4 decimals covers trace nutrients reported in ppm.
    if amount.as_tuple().exponent < -4:  # type: ignore[operator]
        raise ValueError(f"{label} supports at most 4 decimal places")
    return amount


def normalise_unit(value: str | None) -> str | None:
    """Trim a printed unit; blank becomes ``None`` (unit not stated)."""
    if value is None:
        return None
    text = " ".join(value.split())
    return text or None


def validate_sample_date(sample_date: date, *, today: date) -> None:
    """Raise ``ValueError`` for a sample dated in the future."""
    if sample_date > today:
        raise ValueError("The sample date cannot be in the future")


# --- report attachments ---

# Declared upload types accepted for a Soil Health Card / lab report, mapped to the
# extension the server stores it under. The bytes are sniffed again on attach, so this
# only decides whether the request is plausible — never whether the file is real.
REPORT_MIME_EXTENSIONS: dict[str, str] = {
    "application/pdf": "pdf",
    "image/jpeg": "jpg",
    "image/png": "png",
}

REPORT_CONTENT_TYPES: dict[str, str] = {
    "application/pdf": "application/pdf",
    "image/jpeg": "image/jpeg",
    "image/png": "image/png",
}


def report_extension(mime_type: str) -> str:
    """The storage extension for a declared report type. Raises ``ValueError``."""
    key = (mime_type or "").strip().lower()
    try:
        return REPORT_MIME_EXTENSIONS[key]
    except KeyError:
        raise ValueError("Report must be a PDF, JPEG or PNG") from None
