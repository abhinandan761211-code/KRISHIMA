"""Operator-led service quote rules (e.g. drone spraying).

Lifecycle::

    requested --operator quotes--> quoted --farmer accepts--> accepted  (a confirmed rental)
    requested --operator quotes--> quoted --farmer declines-> declined
    requested --operator cancels-> cancelled
    quoted    --operator cancels-> cancelled

Only ``requested`` may be quoted; only a ``quoted`` request may be accepted or declined. On
acceptance the quoted amount becomes a confirmed ``equipment_rental`` for the requested date,
which is what reserves the machine's calendar.
"""

from enum import StrEnum


class ServiceQuoteStatus(StrEnum):
    REQUESTED = "requested"
    QUOTED = "quoted"
    ACCEPTED = "accepted"
    DECLINED = "declined"
    CANCELLED = "cancelled"


SERVICE_QUOTE_STATUSES: tuple[str, ...] = tuple(s.value for s in ServiceQuoteStatus)
