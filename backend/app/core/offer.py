"""Farmer offer rules (Phase 20).

An **offer** is a proposal from a Farmer against a Buyer's purchase request: "I can supply
this much of this listing at this price per kg". It is deliberately **not** an order —

* no stock is reserved and ``available_kg`` is never touched here;
* accepting an offer is a later feature, and it will reserve stock through the normal order
  workflow (confirm-then-order), keeping one place that moves inventory.

Lifecycle::

    pending ──decline (buyer)──> declined
    pending ──withdraw (farmer)─> withdrawn

A pending offer is the farmer's live proposal. Declined and withdrawn offers stay in the
history for the two parties, which is why nothing is deleted.

One pending offer per farmer per request keeps the buyer's decision simple; a farmer who
wants to change terms withdraws (or the new terms are rejected as a duplicate) rather than
piling up proposals.
"""

from enum import StrEnum


class OfferStatus(StrEnum):
    PENDING = "pending"
    ACCEPTED = "accepted"
    DECLINED = "declined"
    WITHDRAWN = "withdrawn"
    # Superseded by a counter-offer the buyer and farmer agreed on: that offer was replaced
    # by a new pending offer at the revised rate, so this one can no longer be accepted.
    SUPERSEDED = "superseded"
    # The buyer has proposed a different price and the farmer has not answered yet. The
    # offer itself is untouched and becomes ``pending`` again if the counter is declined.
    COUNTERED = "countered"


OFFER_STATUSES: tuple[str, ...] = tuple(s.value for s in OfferStatus)

# Statuses that still occupy the farmer's "one open offer" slot. A countered offer keeps
# that slot: its new terms would replace it once agreed, and declining a counter revives it.
OPEN_OFFER_STATUSES: frozenset[str] = frozenset(
    {OfferStatus.PENDING.value, OfferStatus.COUNTERED.value}
)

# Statuses a farmer may still withdraw from (only a live proposal).
WITHDRAWABLE_OFFER_STATUSES: frozenset[str] = frozenset(
    {OfferStatus.PENDING.value, OfferStatus.COUNTERED.value}
)


class CounterStatus(StrEnum):
    """Lifecycle of a buyer's price-only counter-offer on a pending farmer offer.

    open ──agree (farmer)──> agreed      the original offer is superseded
    open ──decline (farmer)─> declined   the original offer is pending again
    open ──withdraw (buyer)─> withdrawn  the buyer takes the counter back
    """

    OPEN = "open"
    AGREED = "agreed"
    DECLINED = "declined"
    WITHDRAWN = "withdrawn"


COUNTER_STATUSES: tuple[str, ...] = tuple(s.value for s in CounterStatus)

# Statuses that count as "the counter is still waiting for the farmer".
OPEN_COUNTER_STATUSES: frozenset[str] = frozenset({CounterStatus.OPEN.value})
