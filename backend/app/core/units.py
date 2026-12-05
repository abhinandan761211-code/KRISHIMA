"""Quantity units: farmers may enter kg or quintals, everything is stored in kg.

1 quintal (भारतीय क्विंटल) = 100 kg, the standard Indian agricultural unit.
Conversion uses ``Decimal`` so no binary floating point is involved.
"""

from decimal import Decimal
from enum import StrEnum

QUINTAL_IN_KG = Decimal("100")
# Largest quantity any stock record may hold (kg). Shared by listings and harvest lots so
# the two can never disagree about what "too large" means.
QUANTITY_MAX = Decimal("100000000")


class QuantityUnit(StrEnum):
    KG = "kg"
    QUINTAL = "quintal"


# Accepted input spellings -> canonical unit.
_UNIT_ALIASES: dict[str, QuantityUnit] = {
    "kg": QuantityUnit.KG,
    "kgs": QuantityUnit.KG,
    "kilogram": QuantityUnit.KG,
    "kilograms": QuantityUnit.KG,
    "quintal": QuantityUnit.QUINTAL,
    "quintals": QuantityUnit.QUINTAL,
    "qtl": QuantityUnit.QUINTAL,
    "q": QuantityUnit.QUINTAL,
}


def parse_unit(value: str) -> QuantityUnit:
    """Normalise a free-form unit string; raises ``ValueError`` for unknown units."""
    key = value.strip().lower()
    try:
        return _UNIT_ALIASES[key]
    except KeyError:
        allowed = ", ".join(sorted(_UNIT_ALIASES))
        raise ValueError(f"unknown quantity unit {value!r}; use one of: {allowed}") from None


def to_kg(value: Decimal, unit: QuantityUnit) -> Decimal:
    """Convert ``value`` in ``unit`` to kilograms."""
    if unit is QuantityUnit.QUINTAL:
        return value * QUINTAL_IN_KG
    return value
