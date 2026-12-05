"""Buyer offer rules on crop listings (Sell My Crops).

This mirrors :mod:`app.core.offer` (farmer offers on a buyer's request) with the roles
swapped: the **buyer** proposes and the **farmer** decides.

Lifecycle::

    pending      --farmer declines----> declined
    pending      --buyer withdraws---> withdrawn
    pending      --farmer counters---> countered   (offer parked until the buyer answers)
    countered    --buyer declines----> pending      (counter declined; original live again)
    countered    --buyer agrees------> superseded    (a new pending offer at the rate)
    pending      --farmer accepts----> accepted      (an order is created + stock reserved)

Only ``pending`` may be accepted. A countered offer is not acceptable until the counter is
resolved, because the farmer has proposed different money and the buyer has not answered.
"""

from enum import StrEnum


class ListingOfferStatus(StrEnum):
    PENDING = "pending"
    ACCEPTED = "accepted"
    DECLINED = "declined"
    WITHDRAWN = "withdrawn"
    SUPERSEDED = "superseded"
    COUNTERED = "countered"


LISTING_OFFER_STATUSES: tuple[str, ...] = tuple(s.value for s in ListingOfferStatus)

# Statuses that still occupy the buyer's "one open offer" slot on a listing.
OPEN_LISTING_OFFER_STATUSES: frozenset[str] = frozenset(
    {ListingOfferStatus.PENDING.value, ListingOfferStatus.COUNTERED.value}
)


class ListingCounterStatus(StrEnum):
    """Lifecycle of a farmer's price-only counter on a pending buyer offer.

    open ──agree (buyer)──> agreed      the original offer is superseded
    open ──decline (buyer)─> declined   the original offer is pending again
    open ──withdraw (farmer)─> withdrawn the farmer takes the counter back
    """

    OPEN = "open"
    AGREED = "agreed"
    DECLINED = "declined"
    WITHDRAWN = "withdrawn"


LISTING_COUNTER_STATUSES: tuple[str, ...] = tuple(s.value for s in ListingCounterStatus)
OPEN_LISTING_COUNTER_STATUSES: frozenset[str] = frozenset({ListingCounterStatus.OPEN.value})
