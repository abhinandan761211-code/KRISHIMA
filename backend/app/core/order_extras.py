"""Pickup details, buyer receipt and order-issue rules (Phase 8A).

Three small vocabularies, kept in ``core`` so the model ``CHECK`` constraints, the
services and the API all agree on one list:

* :class:`IssueCategory` — what a buyer can report (delay, short quantity, quality,
  other).
* :class:`IssueStatus` — ``open -> responded -> closed``.

The buyer receipt has no status column: a row's existence *is* the receipt, which is
what makes "confirm received" idempotent at the database level
(``UNIQUE (order_id)``) rather than only in application code.

Pickup *times* are instants (stored ``TIMESTAMPTZ`` and shown in India time by the
clients). Pickup *dates* stay date-only on the listing, as in Phase 3.
"""

from decimal import Decimal
from enum import StrEnum


class IssueCategory(StrEnum):
    DELAY = "delay"
    SHORT_QUANTITY = "short_quantity"
    QUALITY = "quality"
    OTHER = "other"


ISSUE_CATEGORIES: tuple[str, ...] = tuple(c.value for c in IssueCategory)


class IssueStatus(StrEnum):
    OPEN = "open"
    RESPONDED = "responded"
    CLOSED = "closed"


ISSUE_STATUSES: tuple[str, ...] = tuple(s.value for s in IssueStatus)

# Orders in these states happened or are under way, so a buyer may report a problem.
# ``requested`` and ``cancelled`` orders are excluded: nothing was delivered and no
# stock moved (a request can still be declined, and a cancel releases stock).
ISSUE_REPORTABLE_ORDER_STATUSES = frozenset({"confirmed", "completed"})


def validate_issue_report(
    *, category: IssueCategory, reported_kg: Decimal | None, order_quantity_kg: Decimal
) -> None:
    """Raise ``ValueError`` (mapped to 422/409 by the caller) for an impossible report.

    * A short-quantity report must state how much was short, and the shortfall cannot
      equal or exceed what was ordered.
    * Other categories must not carry a shortfall (it would be meaningless).
    """
    if category == IssueCategory.SHORT_QUANTITY:
        if reported_kg is None:
            raise ValueError("A short-quantity report needs quantity_short_kg")
        if reported_kg <= 0:
            raise ValueError("quantity_short_kg must be greater than zero")
        if reported_kg >= order_quantity_kg:
            raise ValueError(
                f"quantity_short_kg ({reported_kg} kg) must be less than the ordered "
                f"quantity ({order_quantity_kg} kg)"
            )
    elif reported_kg is not None:
        raise ValueError("quantity_short_kg only applies to a short-quantity report")
