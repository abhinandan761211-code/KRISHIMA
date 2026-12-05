"""Manual payment tracking for crop orders (Phase 10).

The pilot moves money **outside** the platform (UPI, bank transfer, cash). This module
does not take payments; it records what both sides agree happened, so neither party has
to rely on a chat thread. Three ideas, kept deliberately small:

* :class:`PaymentStatus` — ``unpaid -> payment_sent -> paid``. ``payment_sent`` means the
  buyer says they paid; ``paid`` means the **farmer confirmed they received it**. Only the
  farmer can move a payment to ``paid``.
* :class:`PaymentMethod` — how it was sent (UPI, bank transfer, cash, other).
* :func:`money` — one place that rounds to paise, so amounts, the computed total and the
  stored columns can never disagree.

Payment status is **separate from delivery status**. ``orders.status`` and
``shipments.status`` are untouched by anything here: an order can be delivered but unpaid,
or paid before delivery.

Phase 11 adds a third idea: **the payable amount is either known or still pending**.
``delivery_charge IS NULL`` means *not agreed yet* — the total is unknown, and no payment
reference can be submitted. An agreed charge of ``0.00`` is a real, final amount (free
delivery) and does allow one. ``payable_locked`` freezes the total that the buyer saw at
the moment they recorded their transfer, so a later charge edit cannot silently change
what was paid for.
"""

from decimal import Decimal, InvalidOperation

from enum import StrEnum

# Money is INR with two decimal places everywhere in the project.
MONEY_QUANT = Decimal("0.01")


class PaymentStatus(StrEnum):
    UNPAID = "unpaid"
    PAYMENT_SENT = "payment_sent"
    PAID = "paid"


PAYMENT_STATUSES: tuple[str, ...] = tuple(s.value for s in PaymentStatus)


class PaymentMethod(StrEnum):
    UPI = "upi"
    BANK_TRANSFER = "bank_transfer"
    CASH = "cash"
    OTHER = "other"


PAYMENT_METHODS: tuple[str, ...] = tuple(m.value for m in PaymentMethod)


# A payment reference exists to let the farmer find the money: a UPI reference, a
# bank UTR, or a short note for cash. These bounds keep it findable and storable.
REFERENCE_MIN_LENGTH = 4
REFERENCE_MAX_LENGTH = 96

# Orders in these states are real deals, so a payment may be recorded. ``requested`` has
# no committed deal yet, and ``cancelled`` releases the stock (a cancellation after money
# moved is a refund question, which this phase does not model).
PAYABLE_ORDER_STATUSES = frozenset({"confirmed", "completed"})


def money(value: Decimal | int | str | None) -> Decimal:
    """Quantise to paise. ``None`` means zero for a charge that was not agreed."""
    if value is None:
        return Decimal("0.00")
    if isinstance(value, Decimal):
        amount = value
    else:
        try:
            amount = Decimal(str(value))
        except InvalidOperation as exc:  # pragma: no cover - callers use validated input
            raise ValueError(f"not a valid amount: {value!r}") from exc
    return amount.quantize(MONEY_QUANT)


def payable_total(*, produce_amount: Decimal, delivery_charge: Decimal | None) -> Decimal | None:
    """What the buyer owes, or ``None`` while the delivery charge is still pending.

    The produce amount is the order's locked ``total_amount`` (snapshotted when the
    order was placed), never the listing's current price, and never re-derived here.
    A charge of ``0`` is a real total (free delivery); only ``None`` means unknown.
    """
    if delivery_charge is None:
        return None
    return money(money(produce_amount) + money(delivery_charge))
