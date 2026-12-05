"""Normalise AI-extracted listing fields into safe, reviewable suggestions (Phase 6A).

Deterministic rules, not AI guesses:

* Crop and district names are matched against the **existing catalogues** (with Hindi
  aliases), so a suggestion is either a valid catalogue value or absent.
* Quantities convert to kg with ``Decimal``: 20 quintals -> 2000 kg.
* Prices convert to **INR per kg**. A price expressed per quintal is divided by 100:
  2400/quintal -> 24/kg. This is the one conversion that silently changes the number's
  meaning, so a per-quintal price is always reported so the UI can show what it did.
* Anything unclear is returned in ``ambiguous``/``missing`` instead of being guessed:
  a price with no unit, a relative date ("kal"), an unknown crop, a partial district.

Nothing here writes to the database.
"""

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation

from app.core.crops import SUPPORTED_CROPS, SUPPORTED_DISTRICTS, CropGrade
from app.core.units import QUINTAL_IN_KG, QuantityUnit, parse_unit

# Hindi/Hinglish aliases for catalogue values. Keys are normalised (lowercase, single
# spaces) and may be Devanagari or Latin transliterations.
CROP_ALIASES: dict[str, str] = {
    "प्याज": "onion", "pyaz": "onion", "pyaj": "onion", "kanda": "onion", "kandha": "onion",
    "टमाटर": "tomato", "tamatar": "tomato", "tamater": "tomato",
    "आलू": "potato", "aalu": "potato", "aloo": "potato", "alu": "potato",
    "गेहूं": "wheat", "गेहूँ": "wheat", "gehu": "wheat", "gehun": "wheat", "gahu": "wheat",
    "चावल": "rice", "chawal": "rice", "चावल": "rice",
    "धान": "paddy", "dhan": "paddy",
    "मक्का": "maize", "makka": "maize", "makai": "maize", "मकई": "maize",
    "सोयाबीन": "soybean", "soyabean": "soybean", "soya": "soybean",
    "कपास": "cotton", "kapas": "cotton", "रूई": "cotton",
    "गन्ना": "sugarcane", "ganna": "sugarcane", "ganne": "sugarcane",
    "मूंगफली": "groundnut", "moongfali": "groundnut", "mungfali": "groundnut", "singdana": "groundnut",
    "सरसों": "mustard", "sarson": "mustard",
    "चना": "gram", "chana": "gram",
    "अरहर": "tur", "तुअर": "tur", "tur": "tur", "toor": "tur", "arhar": "tur", "turar": "tur",
    "मूंग": "moong", "moong": "moong", "mung": "moong",
    "उड़द": "urad", "urad": "urad", "udad": "urad",
    "ज्वार": "jowar", "jowar": "jowar", "jawar": "jowar",
    "बाजरा": "bajra", "bajra": "bajra",
    "रागी": "ragi", "ragi": "ragi",
    "केला": "banana", "kela": "banana",
    "आम": "mango", "aam": "mango",
    "अंगूर": "grapes", "angoor": "grapes",
    "अनार": "pomegranate", "anar": "pomegranate",
    "मिर्च": "chilli", "मिरची": "chilli", "mirchi": "chilli", "mirch": "chilli",
    "हल्दी": "turmeric", "haldi": "turmeric",
    "अदरक": "ginger", "adrak": "ginger",
    "लहसुन": "garlic", "lahsun": "garlic", "lasan": "garlic",
    "पत्तागोभी": "cabbage", "patta gobhi": "cabbage", "cabbage": "cabbage",
    "फूलगोभी": "cauliflower", "phool gobhi": "cauliflower", "fool gobhi": "cauliflower",
    "बैंगन": "brinjal", "baingan": "brinjal", "bhindi": "okra", "भिंडी": "okra",
    "खीरा": "cucumber", "kheera": "cucumber",
    "गाजर": "carrot", "gajar": "carrot",
    "मटर": "peas", "matar": "peas",
    "धनिया": "coriander", "dhaniya": "coriander",
    "जीरा": "cumin", "jeera": "cumin",
}

DISTRICT_ALIASES: dict[str, str] = {
    "नासिक": "nashik", "नाशिक": "nashik", "nasik": "nashik",
    "पुणे": "pune", "poona": "pune",
    "नागपुर": "nagpur",
    "सोलापुर": "solapur", "sholapur": "solapur",
    "जालगांव": "jalgaon", "jalgaon": "jalgaon",
    "औरंगाबाद": "aurangabad",
    "कोल्हापुर": "kolhapur",
    "इंदौर": "indore",
    "भोपाल": "bhopal",
    "जयपुर": "jaipur", "jaipur": "jaipur",
    "लुधियाना": "ludhiana",
    "अमृतसर": "amritsar",
    "पटियाला": "patiala",
    "कर्नाटक": None,  # state, not a district -> ambiguous
}


def _norm(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip().lower()
    text = re.sub(r"\s+", " ", text)
    return text or None


def _decimal(value: object) -> Decimal | None:
    """Parse a number from AI output without inventing precision."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            return Decimal(str(value))
        except InvalidOperation:
            return None
    text = _norm(value)
    if not text:
        return None
    # Strip currency/quantity noise: "₹2400", "2,400", "20 quintal"
    text = text.replace(",", "")
    match = re.search(r"-?\d+(\.\d+)?", text)
    if not match:
        return None
    try:
        return Decimal(match.group(0))
    except InvalidOperation:
        return None


def match_crop(value: object) -> str | None:
    text = _norm(value)
    if not text:
        return None
    direct = " ".join(text.split())
    if direct in SUPPORTED_CROPS:
        return direct
    if direct in CROP_ALIASES and CROP_ALIASES[direct]:
        return CROP_ALIASES[direct]
    # Try the first word (e.g. "onion pyaz").
    first = direct.split(" ")[0]
    if first in SUPPORTED_CROPS:
        return first
    if first in CROP_ALIASES and CROP_ALIASES[first]:
        return CROP_ALIASES[first]
    return None


def match_district(value: object) -> tuple[str | None, bool]:
    """Return ``(district, ambiguous)``.

    A district that is recognisable but not exactly a catalogue value (e.g. "Nashik
    district", or a state name) is reported as ambiguous rather than silently dropped.
    """
    text = _norm(value)
    if not text:
        return None, False
    cleaned = text.replace(" district", "").replace(" जिला", "").replace(" जिल्हा", "").strip()
    if cleaned in SUPPORTED_DISTRICTS:
        return cleaned, False
    if cleaned in DISTRICT_ALIASES and DISTRICT_ALIASES[cleaned]:
        return DISTRICT_ALIASES[cleaned], False
    for known in SUPPORTED_DISTRICTS:
        if cleaned.startswith(known + " ") or cleaned.endswith(" " + known):
            return known, False
    if cleaned in DISTRICT_ALIASES:
        return None, True  # recognised but not a district (e.g. a state name)
    return None, True


def _grade(value: object) -> str | None:
    text = _norm(value)
    if not text:
        return None
    letter = text.upper().replace("GRADE", "").strip()
    if letter in tuple(g.value for g in CropGrade):
        return letter
    return None


def _unit(value: object) -> QuantityUnit | None:
    text = _norm(value)
    if not text:
        return None
    for token in re.split(r"[^a-z\u0900-\u097F]+", text):
        if not token:
            continue
        try:
            return parse_unit(token)
        except ValueError:
            continue
    if "क्विंटल" in text:
        return QuantityUnit.QUINTAL
    if "किलो" in text:
        return QuantityUnit.KG
    return None


def _date(value: object, *, today: date, explicit_only: bool) -> tuple[str | None, bool]:
    """Return ``(iso_date, ambiguous)``. Relative dates are ambiguous, never guessed."""
    text = _norm(value)
    if not text:
        return None, False
    iso = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", text)
    if iso:
        try:
            return date(int(iso.group(1)), int(iso.group(2)), int(iso.group(3))).isoformat(), False
        except ValueError:
            return None, True
    dmy = re.fullmatch(r"(\d{1,2})[/-](\d{1,2})[/-](\d{4})", text)
    if dmy:
        try:
            return date(int(dmy.group(3)), int(dmy.group(2)), int(dmy.group(1))).isoformat(), False
        except ValueError:
            return None, True
    relative = {
        "today": 0, "aaj": 0, "आज": 0,
        "tomorrow": 1, "kal": 1, "कल": 1,
        "parso": 2, "परसों": 2,
    }
    if explicit_only or text in relative:
        return None, True
    return None, True


@dataclass
class NormalizedDraft:
    crop: str | None = None
    grade: str | None = None
    quantity: str | None = None  # as stated, e.g. "20"
    unit: str | None = None  # "quintal" | "kg"
    quantity_kg: str | None = None  # converted
    price_per_kg: str | None = None  # converted, INR/kg
    price_entered: str | None = None  # as stated
    price_entered_unit: str | None = None
    district: str | None = None
    pickup_date: str | None = None
    missing: list[str] = field(default_factory=list)
    ambiguous: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _fmt(value: Decimal) -> str:
    text = format(value.normalize(), "f")
    return text


def normalize_extraction(
    *,
    crop: object,
    grade: object,
    quantity: object,
    unit: object,
    price: object,
    price_unit: object,
    district: object,
    pickup_date: object,
    provider_ambiguous: list[str] | None,
    provider_notes: str | None,
    today: date | None = None,
) -> NormalizedDraft:
    today = today or date.today()
    out = NormalizedDraft()
    ambiguous = set(provider_ambiguous or [])

    # --- crop ---
    matched_crop = match_crop(crop)
    if matched_crop:
        out.crop = matched_crop
    elif _norm(crop):
        ambiguous.add("crop")
        out.notes.append(f"Unrecognised crop {crop!r}; choose one from the list.")

    # --- district ---
    matched_district, district_ambiguous = match_district(district)
    if matched_district:
        out.district = matched_district
    elif district_ambiguous or _norm(district):
        ambiguous.add("district")
        out.notes.append("District was not recognised; choose one from the list.")

    # --- grade ---
    graded = _grade(grade)
    if graded:
        out.grade = graded

    # --- quantity -> kg ---
    qty = _decimal(quantity)
    unit_value = _unit(unit)
    if qty is not None and qty > 0:
        out.quantity = _fmt(qty)
        if unit_value is None:
            # The brief's default: a bare quantity is ambiguous, not silently kg.
            ambiguous.add("unit")
            out.notes.append("Quantity unit wasn't clear; confirm kg or quintal.")
        else:
            out.unit = unit_value.value
            kg = qty * QUINTAL_IN_KG if unit_value == QuantityUnit.QUINTAL else qty
            out.quantity_kg = _fmt(kg)
    elif _norm(quantity):
        ambiguous.add("quantity")
        out.notes.append("Quantity could not be read as a number.")

    # --- price -> INR per kg ---
    amount = _decimal(price)
    if amount is not None and amount > 0:
        out.price_entered = _fmt(amount)
        priced_unit = _unit(price_unit)
        if priced_unit is None:
            # Never guess: a price per quintal is 100x per kg.
            ambiguous.add("price_unit")
            out.notes.append(
                "Price unit is unclear — was that per kg or per quintal? "
                "Choose before publishing."
            )
        else:
            out.price_entered_unit = priced_unit.value
            per_kg = amount / QUINTAL_IN_KG if priced_unit == QuantityUnit.QUINTAL else amount
            out.price_per_kg = _fmt(per_kg)
            if priced_unit == QuantityUnit.QUINTAL:
                out.notes.append(
                    f"Converted {_fmt(amount)} per quintal to {_fmt(per_kg)} per kg."
                )
    elif _norm(price):
        ambiguous.add("price")
        out.notes.append("Price could not be read as a number.")

    # --- pickup date ---
    iso_date, date_ambiguous = _date(pickup_date, today=today, explicit_only=True)
    if iso_date:
        parsed = date.fromisoformat(iso_date)
        if parsed < today:
            ambiguous.add("pickup_date")
            out.notes.append("Pickup date is in the past; choose a new date.")
        else:
            out.pickup_date = iso_date
    elif date_ambiguous or _norm(pickup_date):
        ambiguous.add("pickup_date")
        out.notes.append("Pickup date was relative or unclear; choose an exact date.")

    if provider_notes:
        out.notes.insert(0, provider_notes)

    # --- missing / ambiguous summary ---
    required = {
        "crop": out.crop,
        "grade": out.grade,
        "quantity": out.quantity_kg,
        "price": out.price_per_kg,
        "district": out.district,
        "pickup_date": out.pickup_date,
    }
    out.missing = [name for name, value in required.items() if value is None]
    # A field can be both missing and ambiguous; report each once, ambiguity winning.
    out.ambiguous = sorted(ambiguous | {m for m in out.missing if m in ambiguous})
    out.missing = sorted(m for m in out.missing if m not in set(out.ambiguous))
    return out


__all__ = [
    "CROP_ALIASES",
    "DISTRICT_ALIASES",
    "NormalizedDraft",
    "match_crop",
    "match_district",
    "normalize_extraction",
    "_date",
]
