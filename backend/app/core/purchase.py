"""Purchase request rules (Phase 19).

A **purchase request** is a Buyer or Retailer saying what they want to buy: a crop, a
quantity, a district, the most they will pay per kg, and the date they need it by. Farmers
browse open requests and (in the next feature) make offers.

Quantities are entered in **kg or quintals** and always stored in kg, exactly like
listings. Prices are INR per kg with at most 2 decimals.

"Open" for a farmer
-------------------
A request is visible to farmers only while it is ``open`` **and** its ``required_by`` date
has not passed **in India time** — a request needed by today is still live all day, and one
needed by yesterday is not. The requester keeps seeing their own requests regardless, which
is why expiry is a filter on the browse query rather than a stored status.
"""

from datetime import date
from enum import StrEnum


class RequestStatus(StrEnum):
    OPEN = "open"
    CLOSED = "closed"


REQUEST_STATUSES: tuple[str, ...] = tuple(s.value for s in RequestStatus)

# Same ceiling as a listing quantity, so the two features agree on "too large".
MAX_QUANTITY_KG = 100_000_000
MAX_PRICE_PER_KG = 1_000_000

# A required-by date further out than this is almost certainly a typo.
MAX_REQUIRED_BY_HORIZON_DAYS = 365


def is_expired(required_by: date, *, today: date) -> bool:
    """True when the request's required-by day is before today in India."""
    return required_by < today


def validate_required_by(required_by: date, *, today: date) -> None:
    """Raise ``ValueError`` for a required-by date that is today-or-earlier or too far out."""
    if required_by <= today:
        raise ValueError("required_by must be a future date")
    if (required_by - today).days > MAX_REQUIRED_BY_HORIZON_DAYS:
        raise ValueError(
            f"required_by cannot be more than {MAX_REQUIRED_BY_HORIZON_DAYS} days ahead"
        )
