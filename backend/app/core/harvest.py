"""Harvest lot rules (Phase 15).

A **harvest lot** is a quantity of produce actually harvested from one of the farmer's
crop cycles. It is the stock a listing draws from, so the farmer never lists more than
they picked.

Accounting (all quantities are kilograms)
-----------------------------------------
* ``quantity_kg``          — what was harvested.
* ``allocated_kg``         — what live (active) listings have taken from the lot.
* ``available_kg``         — ``quantity_kg - allocated_kg``: still free to list.

``allocated_kg`` only counts **live** listings. Closing a listing gives its unsold and
unreserved stock back to the lot (see :mod:`app.services.harvest`), while confirmed and
delivered orders stay accounted for through the listing they were sold on.

The input unit the farmer typed (``kg`` or ``quintal``) is kept beside the canonical kg
value for display, the same rule listings follow.
"""

from datetime import date
from decimal import Decimal, InvalidOperation
from enum import StrEnum

from app.core.units import QUANTITY_MAX


class Grade(StrEnum):
    A = "A"
    B = "B"
    C = "C"


GRADES: tuple[str, ...] = tuple(g.value for g in Grade)

# Notes are a short free-text field, not a narrative.
NOTES_MAX_LENGTH = 1000


def normalise_quantity(value: object) -> Decimal:
    """Parse a positive quantity with at most 3 decimals (grams). Raises ``ValueError``."""
    try:
        quantity = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("quantity must be a number") from exc
    if quantity <= 0:
        raise ValueError("quantity must be greater than zero")
    if quantity.as_tuple().exponent < -3:  # type: ignore[operator]
        raise ValueError("quantity supports at most 3 decimal places (grams)")
    if quantity > QUANTITY_MAX:
        raise ValueError(f"quantity exceeds maximum of {QUANTITY_MAX} kg")
    return quantity


def validate_harvest_date(harvest_date: date, *, today: date) -> None:
    """Raise ``ValueError`` for a future harvest — produce cannot be harvested early."""
    if harvest_date > today:
        raise ValueError("The harvest date cannot be in the future")


__all__ = [
    "GRADES",
    "NOTES_MAX_LENGTH",
    "Grade",
    "normalise_quantity",
    "validate_harvest_date",
]
