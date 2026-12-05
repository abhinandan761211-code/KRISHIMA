"""Create in-app notifications from order and shipment events.

Every helper takes an explicit recipient id and an ``event_key`` that encodes the
source event. Inserts are *idempotent per recipient*: if the same event is
recorded twice (a retried request that resolves to the same order, a repeated
confirmation, a double status update), the second insert is a no-op thanks to the
``(user_id, event_key)`` unique constraint.

The helpers only add rows; the caller commits, so a notification is written in
the same transaction as the state change it describes.
"""

from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.notification import Notification
from app.models.order import Order, Shipment
from app.models.shop import ShopProduct


def _payload(order: Order, **extra: object) -> dict:
    data: dict[str, object] = {
        "crop": order.crop,
        "quantity_kg": format(Decimal(order.quantity_kg), ".3f"),
        "district": order.district,
        "order_status": order.status,
    }
    data.update({k: v for k, v in extra.items() if v is not None})
    return dict(data)


def notify(
    db: Session,
    *,
    user_id: int,
    kind: str,
    event_key: str,
    order: Order,
    shipment: Shipment | None = None,
    **extra: object,
) -> Notification | None:
    """Add one notification for ``user_id`` unless that event already reached them."""
    exists = db.scalar(
        select(Notification.id).where(
            Notification.user_id == user_id, Notification.event_key == event_key
        )
    )
    if exists is not None:
        return None
    notification = Notification(
        user_id=user_id,
        kind=kind,
        event_key=event_key,
        order_id=order.id,
        shipment_id=shipment.id if shipment is not None else None,
        payload=_payload(order, **extra),
    )
    db.add(notification)
    # Flush so the row is visible to the duplicate check above within this
    # transaction, and costs the same as the INSERT the commit would do anyway.
    db.flush()
    return notification


# --- event helpers ----------------------------------------------------------


def notify_order_requested(db: Session, order: Order) -> None:
    """A new request reached the owning farmer."""
    notify(
        db,
        user_id=order.farmer_id,
        kind="order_requested",
        event_key=f"order:{order.id}:requested",
        order=order,
        buyer_id=order.buyer_id,
    )


def notify_order_confirmed(db: Session, order: Order) -> None:
    """The buyer's request was confirmed by the farmer."""
    notify(
        db,
        user_id=order.buyer_id,
        kind="order_confirmed",
        event_key=f"order:{order.id}:confirmed",
        order=order,
    )


def notify_order_cancelled(
    db: Session, order: Order, *, actor_role: str, shipment: Shipment | None = None
) -> None:
    """Tell the party that did **not** cancel, plus an assigned transporter."""
    recipients: list[int] = []
    if actor_role == "farmer":
        recipients.append(order.buyer_id)
    else:
        recipients.append(order.farmer_id)
    if shipment is not None and shipment.transporter_id not in recipients:
        recipients.append(shipment.transporter_id)

    for user_id in recipients:
        notify(
            db,
            user_id=user_id,
            kind="order_cancelled",
            event_key=f"order:{order.id}:cancelled",
            order=order,
            shipment=shipment,
            cancelled_by=order.cancelled_by,
        )


def notify_order_completed(db: Session, order: Order, shipment: Shipment | None = None) -> None:
    """Delivery completed the order; both trading parties are told."""
    for user_id in (order.farmer_id, order.buyer_id):
        notify(
            db,
            user_id=user_id,
            kind="order_completed",
            event_key=f"order:{order.id}:completed",
            order=order,
            shipment=shipment,
        )


def notify_shipment_assigned(db: Session, order: Order, shipment: Shipment) -> None:
    """A farmer assigned this shipment to the transporter."""
    notify(
        db,
        user_id=shipment.transporter_id,
        kind="shipment_assigned",
        event_key=f"shipment:{shipment.id}:assigned",
        order=order,
        shipment=shipment,
    )


def notify_shipment_status(
    db: Session, order: Order, shipment: Shipment, to_status: str
) -> None:
    """A transporter moved the shipment; farmer and buyer follow the delivery."""
    for user_id in (order.farmer_id, order.buyer_id):
        notify(
            db,
            user_id=user_id,
            kind="shipment_status",
            event_key=f"shipment:{shipment.id}:{to_status}",
            order=order,
            shipment=shipment,
            shipment_status=to_status,
        )


# --- Phase 8A: pickup details, receipt, issues ------------------------------


def notify_pickup_details(
    db: Session,
    order: Order,
    *,
    shipment: Shipment | None,
    revision: int,
    changed: bool,
) -> None:
    """The farmer set or edited pickup details.

    The assigned transporter gets them (it is their trip); the buyer gets the
    scheduled window. ``revision`` is the pickup-history row count, so a later edit
    notifies again with a distinct event key while a retried *first* set (same
    revision) notifies only once.
    """
    suffix = "changed" if changed else "set"
    recipients: list[int] = [order.buyer_id]
    if shipment is not None and shipment.transporter_id not in recipients:
        recipients.append(shipment.transporter_id)
    for user_id in recipients:
        notify(
            db,
            user_id=user_id,
            kind="pickup_details",
            event_key=f"order:{order.id}:pickup:{suffix}:{revision}",
            order=order,
            shipment=shipment,
            pickup_changed=changed,
        )


def notify_receipt_confirmed(
    db: Session, order: Order, *, shipment: Shipment | None, transporter: int | None
) -> None:
    """The buyer confirmed the goods arrived, closing the loop for the farmer."""
    recipients = [order.farmer_id]
    if transporter is not None and transporter not in recipients:
        recipients.append(transporter)
    for user_id in recipients:
        notify(
            db,
            user_id=user_id,
            kind="receipt_confirmed",
            event_key=f"order:{order.id}:receipt",
            order=order,
            shipment=shipment,
        )


def notify_issue_reported(db: Session, order: Order, *, issue_id: int, category: str) -> None:
    notify(
        db,
        user_id=order.farmer_id,
        kind="issue_reported",
        event_key=f"issue:{issue_id}:reported",
        order=order,
        issue_id=issue_id,
        issue_category=category,
    )


def notify_issue_responded(db: Session, order: Order, *, issue_id: int, category: str) -> None:
    notify(
        db,
        user_id=order.buyer_id,
        kind="issue_responded",
        event_key=f"issue:{issue_id}:responded",
        order=order,
        issue_id=issue_id,
        issue_category=category,
    )


def notify_issue_closed(db: Session, order: Order, *, issue_id: int, category: str) -> None:
    notify(
        db,
        user_id=order.farmer_id,
        kind="issue_closed",
        event_key=f"issue:{issue_id}:closed",
        order=order,
        issue_id=issue_id,
        issue_category=category,
    )


# --- Phase 10: manual payment tracking --------------------------------------
#
# The event key carries a revision for the submission (the buyer may correct a
# reference), but the farmer's confirmation is keyed per order: one confirm, one
# notification, however many times the button is tapped.


def notify_payment_submitted(
    db: Session, order: Order, *, amount: Decimal | None, reference: str
) -> None:
    """The buyer recorded a payment; the owning farmer needs to check the money.

    The event key ends in a sequence number so a *corrected* reference notifies the
    farmer again, while an exact retry (which never reaches this helper) does not.
    """
    previous = db.scalar(
        select(func.count())
        .select_from(Notification)
        .where(
            Notification.user_id == order.farmer_id,
            Notification.event_key.like(f"order:{order.id}:payment:%:submitted"),
        )
    ) or 0
    notify(
        db,
        user_id=order.farmer_id,
        kind="payment_submitted",
        event_key=f"order:{order.id}:payment:{previous + 1}:submitted",
        order=order,
        delivery_charge=format(amount, "f") if amount is not None else None,
        payment_reference=reference,
    )


def notify_payment_confirmed(db: Session, order: Order) -> None:
    """The farmer confirmed the money arrived; the buyer should see it."""
    notify(
        db,
        user_id=order.buyer_id,
        kind="payment_confirmed",
        event_key=f"order:{order.id}:payment:confirmed",
        order=order,
    )


# --- Phase 11: trip quotes and delivery proof --------------------------------
#
# A revised quote notifies with a sequence number (like a corrected payment
# reference), while accepting or declining is keyed per quote so a retry is silent.


def notify_quote_received(
    db: Session, order: Order, shipment: Shipment, *, amount: Decimal, revision: int
) -> None:
    """A transporter sent (or revised) a trip quote; the farmer decides."""
    notify(
        db,
        user_id=order.farmer_id,
        kind="quote_received",
        event_key=f"order:{order.id}:quote:{revision}:received",
        order=order,
        shipment=shipment,
        quote_amount=format(amount, "f"),
    )


def notify_quote_decided(
    db: Session, order: Order, shipment: Shipment, *, quote_id: int, accepted: bool
) -> None:
    """The farmer accepted or declined the quote; the transporter needs to know."""
    notify(
        db,
        user_id=shipment.transporter_id,
        kind="quote_accepted" if accepted else "quote_declined",
        event_key=f"order:{order.id}:quote:{quote_id}:{'accepted' if accepted else 'declined'}",
        order=order,
        shipment=shipment,
    )


def notify_delivery_proof(
    db: Session, order: Order, shipment: Shipment, *, has_photo: bool
) -> None:
    """Delivery proof was attached: tell the buyer (the order is already their view)."""
    notify(
        db,
        user_id=order.buyer_id,
        kind="delivery_proof",
        event_key=f"order:{order.id}:proof:{'photo' if has_photo else 'note'}",
        order=order,
        shipment=shipment,
    )


# --- Phase 12: content moderation -------------------------------------------
#
# Post notifications have no order to point at, so they are written directly. The event
# key carries the moderation action id: hiding, restoring and re-hiding a post each
# notify the author once.


def notify_post_moderated(
    db: Session, *, post_id: int, author_id: int, action_id: int, action: str, reason: str | None
) -> None:
    """Tell the author their post was hidden or restored."""
    kind = "post_hidden" if action == "hide" else "post_restored"
    event_key = f"post:{post_id}:moderation:{action_id}"
    exists = db.scalar(
        select(Notification.id).where(
            Notification.user_id == author_id, Notification.event_key == event_key
        )
    )
    if exists is not None:
        return
    db.add(
        Notification(
            user_id=author_id,
            kind=kind,
            event_key=event_key,
            # The post id travels in the payload: the notifications table has no
            # post column, and adding one is not needed for this notice.
            payload={"post_id": post_id, "action": action, "reason": reason},
        )
    )
    db.flush()


# --- Phase 24/36: shop product low stock -------------------------------------
#
# A shop-product notice has no order to point at, so it is written directly (like a post
# moderation notice), carrying ``product_id`` instead of ``order_id``.
#
# Duplicate safety has two layers:
#
# 1. Both stock-moving call sites fire only on a real above → at/below transition, read from
#    the row lock, so a drop while already low or a retried confirmation never reaches here.
# 2. The event key carries a **per-product sequence**: the number of low-stock alerts this
#    product has already produced, plus one. First fall → ``...:1``; a second low period (after
#    a restock) → ``...:2``. Two alerts for one low period would want the same number, and the
#    ``(user_id, event_key)`` unique constraint makes the second a no-op.


def notify_low_stock(
    db: Session,
    product: ShopProduct,
    *,
    retailer_id: int,
    order_id: int | None = None,
    sellable_units: int | None = None,
) -> Notification | None:
    """One alert per low period, for the shop's owner (the ``retailer_id``).

    Call only on a published product that has just moved from above its threshold to at or
    below it. Returns ``None`` if this low period was already announced.

    ``sellable_units`` is the quantity the low-stock rule was actually applied to. It defaults
    to ``product.stock_units`` (the Phase-24/25 behaviour) and is passed explicitly when
    sellable stock spans batches, so the alert quotes the same number the rule used.
    """
    available = product.stock_units if sellable_units is None else sellable_units
    previous = db.scalar(
        select(func.count())
        .select_from(Notification)
        .where(
            Notification.user_id == retailer_id,
            Notification.kind == "low_stock",
            Notification.product_id == product.id,
        )
    ) or 0
    event_key = f"product:{product.id}:low_stock:{previous + 1}"
    exists = db.scalar(
        select(Notification.id).where(
            Notification.user_id == retailer_id, Notification.event_key == event_key
        )
    )
    if exists is not None:
        return None
    notification = Notification(
        user_id=retailer_id,
        kind="low_stock",
        event_key=event_key,
        # ``notifications.order_id`` references crop ``orders``, not ``shop_orders``, so a shop
        # order is carried in the payload rather than as an FK.
        product_id=product.id,
        payload={
            "product_id": product.id,
            "product_name": product.name,
            "stock_units": available,
            "low_stock_threshold": product.low_stock_threshold,
            "unit_label": product.unit_label,
            "shop_order_id": order_id,
        },
    )
    db.add(notification)
    # Flush so a second call in this transaction sees it, exactly like ``notify`` above.
    db.flush()
    return notification


# --- Worker Account: hiring notifications (no order FK) ----------------------


def notify_hiring(
    db: Session,
    *,
    user_id: int,
    kind: str,
    event_key: str,
    payload: dict | None = None,
) -> Notification | None:
    """One hiring/worker notification for ``user_id`` unless that event already reached them.

    Hiring has no crop ``order``, so unlike :func:`notify` this writes no ``order_id``. The
    ``event_key`` (e.g. ``invitation:12:sent``) keeps repeated actions idempotent.
    """
    exists = db.scalar(
        select(Notification.id).where(
            Notification.user_id == user_id, Notification.event_key == event_key
        )
    )
    if exists is not None:
        return None
    notification = Notification(
        user_id=user_id,
        kind=kind,
        event_key=event_key,
        payload=payload,
    )
    db.add(notification)
    db.flush()
    return notification
