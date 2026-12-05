"""Manual payment tracking for crop orders (Phase 10).

Access follows the project convention: a caller who is not a party to the order gets a
**404**; a party acting out of turn (the farmer submitting a payment reference, the buyer
confirming the farmer's money) gets an honest **403**.

Concurrency and retries
-----------------------
Every mutation takes the **order row lock** first (``lock_order``), the same global order
→ payment lock order used by cancel, pickup and delivery, so a payment change cannot
interleave with a cancellation. On top of that:

* ``UNIQUE (order_id)`` on ``order_payments`` means two simultaneous first writes cannot
  both insert; the loser rolls back to its savepoint and re-reads the winner.
* A submission with the **same** method and reference is a retry: it returns the stored
  row unchanged (``200``) and sends no second notification. A **different** reference is a
  corrected submission, recorded as a ``reference_updated`` event.
* Confirmation is idempotent the same way (``200``), and a second, *different* confirm can
  never move a ``paid`` row.
* Small integer amounts are expressed through ``Decimal`` and quantised to paise in one
  place (``core.payments.money``) so the displayed total and the stored total agree.

Payment status is separate from delivery status: nothing here reads or writes
``orders.status`` or ``shipments.status``.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.order_status import OrderStatus
from app.core.payments import (
    PAYABLE_ORDER_STATUSES,
    PaymentMethod,
    PaymentStatus,
    money,
    payable_total,
)
from app.models.order import Order
from app.models.payment import OrderPayment, OrderPaymentEvent
from app.models.user import User
from app.services.notifications import notify_payment_confirmed, notify_payment_submitted


def _not_found() -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, detail="Order not found")


def _require_party(order: Order, user: User) -> None:
    """A caller who is not a party to the sale gets 404, so ids are never confirmed."""
    if user.id not in (order.farmer_id, order.buyer_id):
        raise _not_found()


def _forbidden(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_403_FORBIDDEN, detail=detail)


def _conflict(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, detail=detail)


def payment_for(db: Session, order_id: int) -> OrderPayment | None:
    return db.scalars(
        select(OrderPayment).where(OrderPayment.order_id == order_id)
    ).first()


def payment_events(db: Session, order_id: int) -> list[OrderPaymentEvent]:
    return list(
        db.scalars(
            select(OrderPaymentEvent)
            .where(OrderPaymentEvent.order_id == order_id)
            .order_by(OrderPaymentEvent.id)
        ).all()
    )


def _require_payable(order: Order) -> None:
    if order.status == OrderStatus.CANCELLED.value:
        raise _conflict("This order was cancelled; there is no payment to record")
    if order.status not in PAYABLE_ORDER_STATUSES:
        raise _conflict(
            "Payments can be recorded once the farmer has confirmed the order "
            f"(order is '{order.status}')"
        )


def _event(
    db: Session,
    order: Order,
    *,
    event: str,
    actor: User,
    actor_role: str,
    amount: Decimal | None = None,
    reference: str | None = None,
    method: str | None = None,
) -> None:
    db.add(
        OrderPaymentEvent(
            order_id=order.id,
            event=event,
            amount=money(amount) if amount is not None else None,
            reference=reference,
            method=method,
            actor_id=actor.id,
            actor_role=actor_role,
        )
    )
    db.flush()


def _get_or_create(db: Session, order: Order) -> tuple[OrderPayment, bool]:
    """Return the order's payment row, inserting an ``unpaid`` one if missing.

    Safe under concurrency: the unique index decides, and the loser re-reads the row the
    winner inserted (rolling back only to this statement's savepoint).
    """
    existing = db.scalars(
        select(OrderPayment).where(OrderPayment.order_id == order.id).with_for_update()
    ).first()
    if existing is not None:
        # Lock order is always **order row, then payment row** (both writers, charge and
        # submission, take them in this sequence). The lock may have been waited on by a
        # racing request that changed the charge, so re-read the row before deciding.
        db.refresh(existing)
        return existing, False

    row = OrderPayment(
        order_id=order.id,
        farmer_id=order.farmer_id,
        buyer_id=order.buyer_id,
        delivery_charge=None,
        status=PaymentStatus.UNPAID.value,
    )
    db.add(row)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        won = db.scalars(
            select(OrderPayment).where(OrderPayment.order_id == order.id).with_for_update()
        ).first()
        if won is None:  # pragma: no cover - only if it was deleted between statements
            raise
        return won, False
    return row, True


# --- delivery charge --------------------------------------------------------


def set_delivery_charge(
    db: Session,
    order: Order,
    farmer: User,
    *,
    delivery_charge: Decimal,
    actor_label: str = "farmer",
    quoted_amount: Decimal | None = None,
) -> tuple[OrderPayment, bool]:
    """Agree the delivery charge. Returns ``(row, changed)``.

    Two callers use this, both holding the order row lock and then the payment row
    lock, in the same order ``submit_payment`` uses:

    * the farmer typing a charge for a trip arranged directly (``actor_label="farmer"``);
    * the farmer accepting the transporter's trip quote (``actor_label="quote_accepted"``,
      with ``quoted_amount`` recorded on the event).

    ``delivery_charge IS NULL`` means *pending*; an explicit ``0`` is a real total.
    Once the buyer has recorded a payment (``payment_sent``) or the farmer confirmed it
    (``paid``), the payable amount is **locked** and the charge can no longer change —
    changing it behind a submitted reference would silently alter what the buyer paid.
    Re-sending the same amount is a no-op (``changed=False``).
    """
    if farmer.id != order.farmer_id:
        _require_party(order, farmer)  # another farmer is 404; the buyer is 403
        raise _forbidden("Only the farmer who sold this order can set the delivery charge")
    _require_payable(order)

    amount = money(delivery_charge)
    row, _created = _get_or_create(db, order)
    if row.delivery_charge is not None and money(row.delivery_charge) == amount:
        return row, False
    if row.status != PaymentStatus.UNPAID.value:
        raise _conflict(
            "The buyer has already recorded a payment; the payable amount is locked "
            "and the delivery charge can no longer change"
        )
    row.delivery_charge = amount
    row.payable_locked = None  # a new agreement re-opens the total until it is paid
    _event(
        db,
        order,
        event="charge_set",
        actor=farmer,
        actor_role=actor_label,
        amount=quoted_amount if quoted_amount is not None else amount,
    )
    db.flush()
    return row, True


# --- buyer submits a payment ------------------------------------------------


def submit_payment(
    db: Session,
    order: Order,
    buyer: User,
    *,
    method: PaymentMethod,
    reference: str,
    expected_total: Decimal | None,
) -> tuple[OrderPayment, bool]:
    """The buyer records how they paid. Returns ``(row, changed)``.

    ``expected_total`` is the total the buyer was looking at. It must equal the current
    payable total (``409`` otherwise), so a stale screen — a charge that changed after
    the page loaded — can never submit money against an amount that no longer applies.
    The amount is then **locked** on the payment row.

    ``changed=False`` when this is an exact retry (same method, same reference), so a
    double tap or a resend after a dropped response is harmless and silent. A different
    reference on an already-sent payment is a deliberate correction and is recorded.
    """
    if buyer.id != order.buyer_id:
        _require_party(order, buyer)  # another buyer is 404; the farmer is 403
        raise _forbidden("Only the buyer of this order can submit a payment reference")
    _require_payable(order)

    row, _created = _get_or_create(db, order)

    if row.status == PaymentStatus.PAID.value:
        raise _conflict("The farmer has already confirmed this payment as received")

    ref = reference.strip()
    if (
        row.status == PaymentStatus.PAYMENT_SENT.value
        and row.method == method.value
        and row.reference == ref
        and row.payable_locked is not None
        and expected_total is not None
        and money(expected_total) == money(row.payable_locked)
    ):
        return row, False  # exact retry

    if row.delivery_charge is None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail=(
                "The final amount is not known yet: the delivery charge is still pending. "
                "Wait for the farmer to agree it (or accept a transporter quote) before paying."
            ),
        )
    current_total = money(money(order.total_amount) + money(row.delivery_charge))
    if expected_total is None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail=(
                f"This order's payable amount is ₹{current_total} (crop + delivery). "
                "Reload the order and submit the amount you actually paid."
            ),
        )
    if money(expected_total) != current_total:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail=(
                f"The amount changed since you loaded this order: it is now ₹{current_total} "
                f"but you submitted ₹{money(expected_total)}. Reload and check the total "
                "before recording the payment."
            ),
        )

    first_submission = row.status == PaymentStatus.UNPAID.value
    row.payable_locked = current_total
    row.method = method.value
    row.reference = ref
    row.submitted_by = buyer.id
    row.submitted_at = datetime.now(UTC)
    row.status = PaymentStatus.PAYMENT_SENT.value

    _event(
        db,
        order,
        event="submitted" if first_submission else "reference_updated",
        actor=buyer,
        actor_role="buyer",
        amount=row.delivery_charge,
        reference=ref,
        method=method.value,
    )
    notify_payment_submitted(db, order, amount=row.delivery_charge, reference=ref)
    db.flush()
    return row, True


# --- farmer confirms receipt of the money -----------------------------------


def confirm_payment(
    db: Session, order: Order, farmer: User
) -> tuple[OrderPayment, bool]:
    """The owning farmer confirms the money arrived. Returns ``(row, changed)``.

    A second confirm is an exact retry (``changed=False``); a row that is already
    ``paid`` never moves again, whichever farmer calls it.
    """
    if farmer.id != order.farmer_id:
        _require_party(order, farmer)  # another farmer is 404; the buyer is 403
        raise _forbidden("Only the farmer who sold this order can confirm the payment")
    _require_payable(order)

    row = payment_for(db, order.id)
    if row is None:
        raise _conflict("The buyer has not submitted a payment reference yet")
    if row.status == PaymentStatus.PAID.value:
        return row, False
    if row.status != PaymentStatus.PAYMENT_SENT.value:
        raise _conflict("The buyer has not submitted a payment reference yet")

    row.status = PaymentStatus.PAID.value
    row.confirmed_by = farmer.id
    row.confirmed_at = datetime.now(UTC)
    _event(
        db,
        order,
        event="confirmed",
        actor=farmer,
        actor_role="farmer",
        amount=row.delivery_charge,
        reference=row.reference,
        method=row.method,
    )
    notify_payment_confirmed(db, order)
    db.flush()
    return row, True


# --- read model -------------------------------------------------------------


def payment_summary(order: Order, row: OrderPayment | None) -> dict:
    """The amounts plus status for one order, whether or not a row exists yet.

    * ``produce_amount`` — the order's locked ``total_amount``.
    * ``delivery_charge`` — ``None`` while **pending**, otherwise the agreed amount
      (``0.00`` is a real, final amount: free delivery).
    * ``total_payable`` — their sum, or ``None`` while the charge is pending.
    * ``amount_known`` — the single flag the UI needs: until it is true, the buyer cannot
      record a payment and the screen shows *"delivery charge pending"*.
    * ``payment_locked`` — the total frozen when the buyer recorded the payment.
    """
    produce = money(order.total_amount)
    charge = (
        money(row.delivery_charge)
        if row is not None and row.delivery_charge is not None
        else None
    )
    return {
        "order_id": order.id,
        "produce_amount": produce,
        "delivery_charge": charge,
        "total_payable": payable_total(produce_amount=produce, delivery_charge=charge),
        "amount_known": charge is not None,
        "status": row.status if row is not None else PaymentStatus.UNPAID.value,
        "method": row.method if row is not None else None,
        "reference": row.reference if row is not None else None,
        "payment_locked": (
            money(row.payable_locked) if row is not None and row.payable_locked is not None else None
        ),
        "submitted_at": row.submitted_at if row is not None else None,
        "confirmed_at": row.confirmed_at if row is not None else None,
    }


def payments_needing_reconciliation(db: Session) -> list[dict]:
    """Older payment records whose delivery charge was still pending when money moved.

    Phase 10 allowed a buyer to record a payment before the charge was agreed, so such a
    row has ``status`` of ``payment_sent``/``paid`` but no agreed charge, and — because
    the total was unknown — no locked amount. Those rows are **not rewritten**: the
    report lists them so a person can reconcile the real amount with the parties.
    """
    rows = db.execute(
        select(
            OrderPayment.order_id,
            OrderPayment.status,
            OrderPayment.reference,
            OrderPayment.method,
            OrderPayment.submitted_at,
            OrderPayment.delivery_charge,
            OrderPayment.payable_locked,
            Order.total_amount,
        )
        .join(Order, Order.id == OrderPayment.order_id)
        .where(
            OrderPayment.status != PaymentStatus.UNPAID.value,
            OrderPayment.delivery_charge.is_(None),
        )
        .order_by(OrderPayment.order_id)
    ).all()
    return [
        {
            "order_id": order_id,
            "status": row_status,
            "reference": reference,
            "method": method,
            "submitted_at": submitted_at,
            "reason": "payment recorded while the delivery charge was pending",
            # What IS known. The delivery charge is the missing piece, so the total is
            # None here and neither side should be shown a number the other never saw.
            "produce_amount": money(total_amount),
            "delivery_charge": None,
            "amount_known": False,
            "total_payable": None,
            "payment_locked": money(payable_locked) if payable_locked is not None else None,
        }
        for (
            order_id,
            row_status,
            reference,
            method,
            submitted_at,
            _charge,
            payable_locked,
            total_amount,
        ) in rows
    ]


__all__ = [
    "confirm_payment",
    "payment_events",
    "payment_for",
    "payment_summary",
    "payments_needing_reconciliation",
    "set_delivery_charge",
    "submit_payment",
]
