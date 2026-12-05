"""Trip quotes and delivery proof rules (Phase 11).

Two small vocabularies, kept in ``core`` so the model ``CHECK`` constraints, the
services, the API and the UI all agree on one list:

:class:`QuoteStatus`
    ``quoted`` -> ``accepted`` | ``declined`` | ``superseded``.

    * The **assigned transporter** writes a fixed deposit-free trip quote in INR.
    * The **owning farmer** accepts it (which becomes the order's agreed delivery
      charge) or declines it.
    * A revised quote marks the previous open quote ``superseded``; a declined quote
      stays on the record so the negotiation is visible to both sides.

:class:`DeliveryProof`
    The optional photo + note a transporter attaches when marking a shipment
    ``delivered``. The proof never replaces the buyer's receipt: the receipt is still a
    separate, buyer-only action.
"""

from enum import StrEnum


class QuoteStatus(StrEnum):
    QUOTED = "quoted"
    ACCEPTED = "accepted"
    DECLINED = "declined"
    SUPERSEDED = "superseded"


QUOTE_STATUSES: tuple[str, ...] = tuple(s.value for s in QuoteStatus)

# Only one *open* quote may exist per order at a time. Accepting, declining or
# replacing it closes the previous one, which is what a partial unique index enforces.
OPEN_QUOTE_STATUSES = frozenset({QuoteStatus.QUOTED.value})


class DeliveryProof(StrEnum):
    """How delivery was evidenced. Text-only proof is still a real proof record."""

    NONE = "none"  # the transporter chose not to attach anything
    NOTE = "note"
    PHOTO = "photo"


DELIVERY_PROOF_KINDS: tuple[str, ...] = tuple(p.value for p in DeliveryProof)

# Delivery photos live in their own private bucket, separate from post videos, so an
# image policy can never be applied to a video bucket by mistake.
PROOF_MAX_BYTES = 8 * 1024 * 1024  # 8 MB is plenty for a phone camera photo
PROOF_ALLOWED_MIME = ("image/jpeg", "image/png", "image/webp")
PROOF_NOTE_MAX_LENGTH = 500
