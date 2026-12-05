"""Transport booking rules (Transport Services).

A standalone transport booking is a small, forward-only machine::

    requested ──transporter quotes──> quoted ──requester accepts──> accepted
    requested/quoted ──requester or transporter cancels──> cancelled
    accepted ──transporter picks up──> picked_up ──> in_transit ──> delivered

A requester may accept a quote only from a transporter who is assigned to the booking. The
transporter is chosen at booking time (``transporter_id``), which keeps acceptance simple and
lets the exact locations stay party-only from the start.
"""

from enum import StrEnum

# Vehicle types a transport booking may name — the same catalogue vehicles use.
TRANSPORT_VEHICLE_TYPES = ("truck", "tempo", "tractor_trolley", "pickup", "van", "other")


class TransportBookingStatus(StrEnum):
    REQUESTED = "requested"
    QUOTED = "quoted"
    ACCEPTED = "accepted"
    PICKED_UP = "picked_up"
    IN_TRANSIT = "in_transit"
    DELIVERED = "delivered"
    CANCELLED = "cancelled"


TRANSPORT_BOOKING_STATUSES: tuple[str, ...] = tuple(s.value for s in TransportBookingStatus)

# Allowed single forward steps (transporter-driven) and cancellation windows.
TRANSPORT_TRANSITIONS: dict[str, TransportBookingStatus] = {
    TransportBookingStatus.ACCEPTED.value: TransportBookingStatus.PICKED_UP,
    TransportBookingStatus.PICKED_UP.value: TransportBookingStatus.IN_TRANSIT,
    TransportBookingStatus.IN_TRANSIT.value: TransportBookingStatus.DELIVERED,
}

# Statuses a booking may be cancelled from.
CANCELLABLE_TRANSPORT_STATUSES: frozenset[str] = frozenset(
    {
        TransportBookingStatus.REQUESTED.value,
        TransportBookingStatus.QUOTED.value,
        TransportBookingStatus.ACCEPTED.value,
    }
)

TERMINAL_TRANSPORT_STATUSES: frozenset[str] = frozenset(
    {TransportBookingStatus.DELIVERED.value, TransportBookingStatus.CANCELLED.value}
)
