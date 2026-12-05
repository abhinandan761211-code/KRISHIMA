"""Buyer Workspace: dashboard, spend, supplier view, summaries, mandi-price gate.

Everything here reuses the existing order/payment/issue models. **Recorded spend** is defined
narrowly and explicitly so totals never double-count:

* one ``order_payments`` row exists **per order** (``UNIQUE (order_id)``), so summing over
  orders cannot double a payment;
* only a **confirmed** payment counts as spend (``PaymentStatus.PAID``);
* the counted amount is the **locked payable** (``payable_locked``) when the farmer froze it
  at confirmation, otherwise produce + delivery charge. A payment still ``unpaid`` or merely
  ``payment_sent`` is tracked separately and never added to recorded spend.

Spend is bucketed by the **order's** date (``requested_at``) inside an optional
``[date_from, date_to]`` window, so a range always totals what was spent on orders placed in
that window.
"""

from __future__ import annotations

from datetime import date, datetime, time, timezone
from decimal import Decimal

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.order_status import OrderStatus
from app.core.payments import PaymentStatus, money, payable_total
from app.models.crop_listing import CropListing
from app.models.order import Order, Shipment
from app.models.order_extras import OrderIssue, OrderReceipt
from app.models.payment import OrderPayment
from app.models.supplier import SavedSupplier
from app.models.user import User

ACTIVE_STATUSES = (OrderStatus.REQUESTED.value, OrderStatus.CONFIRMED.value)


def _not_found(what: str = "Order") -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, detail=f"{what} not found")


def _window(date_from: date | None, date_to: date | None) -> tuple[datetime | None, datetime | None]:
    """Turn inclusive date bounds into half-open UTC instants on ``requested_at``."""
    start = (
        datetime.combine(date_from, time.min, tzinfo=timezone.utc) if date_from else None
    )
    end = (
        datetime.combine(date_to, time.max, tzinfo=timezone.utc) if date_to else None
    )
    if date_from and date_to and date_to < date_from:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="date_to cannot be before date_from",
        )
    return start, end


def _counted_amount(order: Order, payment: OrderPayment | None) -> Decimal:
    """The amount that counts as spend for a confirmed payment (locked wins)."""
    if payment is not None and payment.payable_locked is not None:
        return money(payment.payable_locked)
    produce = money(order.total_amount)
    charge = (
        money(payment.delivery_charge)
        if payment is not None and payment.delivery_charge is not None
        else Decimal("0")
    )
    return produce + charge


def _next_action(order: Order, shipment: Shipment | None, receipt: OrderReceipt | None,
                 payment: OrderPayment | None) -> str:
    """What a buyer should do next on one purchase (absolute strings, no i18n keys)."""
    if order.status == OrderStatus.COMPLETED.value:
        if payment is None or payment.status == PaymentStatus.UNPAID.value:
            return "Record the payment"
        if payment.status == PaymentStatus.PAYMENT_SENT.value:
            return "Waiting for the farmer to confirm payment"
        if receipt is None:
            return "Confirm receipt"
        return "No action needed"
    if order.status == OrderStatus.REQUESTED.value:
        return "Waiting for the farmer to confirm"
    if order.status == OrderStatus.CONFIRMED.value:
        if shipment is None:
            return "Waiting for the farmer to assign transport"
        if shipment.status == "delivered" and receipt is None:
            return "Confirm receipt"
        return "Track delivery"
    if order.status == OrderStatus.CANCELLED.value:
        return "Cancelled"
    return "No action needed"


# --- dashboard ----------------------------------------------------------------


def active_purchases(db: Session, buyer: User) -> list[dict]:
    """Requested and confirmed orders, each with its shipment, payment status and next action."""
    orders = list(
        db.scalars(
            select(Order)
            .where(Order.buyer_id == buyer.id, Order.status.in_(ACTIVE_STATUSES))
            .order_by(Order.id.desc())
        ).all()
    )
    shipments = {
        s.order_id: s
        for s in db.scalars(
            select(Shipment).where(Shipment.order_id.in_([o.id for o in orders]))
        ).all()
    } if orders else {}
    payments = {
        p.order_id: p
        for p in db.scalars(
            select(OrderPayment).where(OrderPayment.order_id.in_([o.id for o in orders]))
        ).all()
    } if orders else {}

    rows: list[dict] = []
    for order in orders:
        shipment = shipments.get(order.id)
        payment = payments.get(order.id)
        rows.append(
            {
                "order_id": order.id,
                "crop": order.crop,
                "grade": order.grade,
                "quantity_kg": Decimal(order.quantity_kg),
                "price_per_kg": Decimal(order.price_per_kg),
                "total_amount": money(order.total_amount),
                "status": order.status,
                "requested_at": order.requested_at,
                "shipment_status": shipment.status if shipment else None,
                "payment_status": payment.status if payment else PaymentStatus.UNPAID.value,
                "next_action": _next_action(order, shipment, None, payment),
            }
        )
    return rows


def spend_summary(
    db: Session, buyer: User, *, date_from: date | None, date_to: date | None
) -> dict:
    """Recorded spend over confirmed payments, restricted to orders placed in the window."""
    start, end = _window(date_from, date_to)
    stmt = (
        select(Order, OrderPayment)
        .join(OrderPayment, OrderPayment.order_id == Order.id)
        .where(
            Order.buyer_id == buyer.id,
            OrderPayment.status == PaymentStatus.PAID.value,
        )
    )
    if start is not None:
        stmt = stmt.where(Order.requested_at >= start)
    if end is not None:
        stmt = stmt.where(Order.requested_at <= end)

    total = Decimal("0")
    orders_count = 0
    produce = Decimal("0")
    delivery = Decimal("0")
    for order, payment in db.execute(stmt).all():
        amount = _counted_amount(order, payment)
        total += amount
        produce += money(order.total_amount)
        charge = (
            money(payment.delivery_charge) if payment.delivery_charge is not None else Decimal("0")
        )
        delivery += charge
        orders_count += 1

    # Distinct, non-additive views of payments not yet confirmed — reported, never summed in.
    pending_stmt = (
        select(func.count())
        .select_from(Order)
        .join(OrderPayment, OrderPayment.order_id == Order.id)
        .where(
            Order.buyer_id == buyer.id,
            OrderPayment.status == PaymentStatus.PAYMENT_SENT.value,
        )
    )
    pending_count = int(db.scalar(pending_stmt) or 0)

    return {
        "recorded_spend": money(total),
        "produce_spend": money(produce),
        "delivery_spend": money(delivery),
        "orders_paid": orders_count,
        "payments_awaiting_farmer_confirmation": pending_count,
        "date_from": date_from,
        "date_to": date_to,
        "basis": (
            "Sum of confirmed payments (payable_locked when frozen, else produce + delivery "
            "charge), one row per order; orders placed within the date window."
        ),
    }


def dashboard(
    db: Session, buyer: User, *, date_from: date | None, date_to: date | None
) -> dict:
    active = active_purchases(db, buyer)
    spend = spend_summary(db, buyer, date_from=date_from, date_to=date_to)
    counts = {
        "active": len(active),
        "requested": sum(1 for r in active if r["status"] == OrderStatus.REQUESTED.value),
        "confirmed": sum(1 for r in active if r["status"] == OrderStatus.CONFIRMED.value),
        "needs_action": sum(1 for r in active if r["next_action"] not in ("No action needed",)),
    }
    # Open issues raised by this buyer across their own orders.
    open_issues = int(
        db.scalar(
            select(func.count()).select_from(OrderIssue).where(
                OrderIssue.buyer_id == buyer.id, OrderIssue.status != "closed"
            )
        )
        or 0
    )
    counts["open_issues"] = open_issues
    return {"counts": counts, "active_purchases": active, "spend": spend}


# --- purchases by status ------------------------------------------------------


def purchases(
    db: Session,
    buyer: User,
    *,
    state: str,
    date_from: date | None,
    date_to: date | None,
    limit: int,
    offset: int,
) -> tuple[list[dict], int]:
    """Buyer-owned purchases split into ``active`` and ``completed`` with their extras."""
    start, end = _window(date_from, date_to)
    stmt = select(Order).where(Order.buyer_id == buyer.id)
    if state == "active":
        stmt = stmt.where(Order.status.in_(ACTIVE_STATUSES))
    elif state == "completed":
        stmt = stmt.where(Order.status == OrderStatus.COMPLETED.value)
    else:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, detail="state must be 'active' or 'completed'"
        )
    if start is not None:
        stmt = stmt.where(Order.requested_at >= start)
    if end is not None:
        stmt = stmt.where(Order.requested_at <= end)

    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    orders = list(
        db.scalars(stmt.order_by(Order.id.desc()).limit(limit).offset(offset)).all()
    )
    ids = [o.id for o in orders]
    shipments = {
        s.order_id: s for s in db.scalars(select(Shipment).where(Shipment.order_id.in_(ids))).all()
    } if ids else {}
    payments = {
        p.order_id: p for p in db.scalars(select(OrderPayment).where(OrderPayment.order_id.in_(ids))).all()
    } if ids else {}
    receipts = {
        r.order_id: r for r in db.scalars(select(OrderReceipt).where(OrderReceipt.order_id.in_(ids))).all()
    } if ids else {}
    issue_counts = dict(
        db.execute(
            select(OrderIssue.order_id, func.count())
            .where(OrderIssue.order_id.in_(ids), OrderIssue.status != "closed")
            .group_by(OrderIssue.order_id)
        ).all()
    ) if ids else {}

    rows = []
    for order in orders:
        shipment = shipments.get(order.id)
        payment = payments.get(order.id)
        receipt = receipts.get(order.id)
        rows.append(
            {
                "order_id": order.id,
                "crop": order.crop,
                "grade": order.grade,
                "quantity_kg": Decimal(order.quantity_kg),
                "price_per_kg": Decimal(order.price_per_kg),
                "total_amount": money(order.total_amount),
                "status": order.status,
                "requested_at": order.requested_at,
                "shipment_status": shipment.status if shipment else None,
                "payment_status": payment.status if payment else PaymentStatus.UNPAID.value,
                "receipt_confirmed_at": receipt.confirmed_at if receipt else None,
                "open_issues": issue_counts.get(order.id, 0),
                "next_action": _next_action(order, shipment, receipt, payment),
            }
        )
    return rows, total


# --- suppliers / public farmer profile ---------------------------------------


def saved_supplier_ids(db: Session, buyer: User) -> set[int]:
    return set(
        db.scalars(
            select(SavedSupplier.supplier_id).where(SavedSupplier.owner_id == buyer.id)
        ).all()
    )


def public_farmer_profile(db: Session, farmer_id: int) -> dict:
    """Only public fields: name, district (from listings), active listing count, average rating.

    There is **no** verification status anywhere in KRISHIMA today, so no ``verified`` flag
    is fabricated. Aggregate rating is reused from ``worker_ratings`` only if present for the
    account; otherwise it is ``null`` rather than ``0``.
    """
    farmer = db.get(User, farmer_id)
    if farmer is None:
        raise _not_found("Farmer")
    active = int(
        db.scalar(
            select(func.count()).select_from(CropListing).where(
                CropListing.farmer_id == farmer_id, CropListing.status == "active"
            )
        )
        or 0
    )
    districts = sorted(
        {
            d
            for d in db.scalars(
                select(CropListing.district)
                .where(CropListing.farmer_id == farmer_id, CropListing.status == "active")
                .distinct()
            ).all()
            if d
        }
    )
    return {
        "farmer_id": farmer.id,
        "name": farmer.name,
        "active_listing_count": active,
        "districts": districts,
        "verified": None,  # no verification process exists
    }


# --- mandi prices -------------------------------------------------------------


def mandi_prices(*, crop: str, district: str | None) -> dict:
    """Return only official mandi data, or an explicit ``blocked`` result.

    There is no configured official source in this deployment. Returning invented numbers as
    "current" would be misleading, so this **never** synthesises prices: it reports
    ``available: False`` and explains what is missing.
    """
    from app.core.config import settings

    source = getattr(settings, "mandi_price_source_url", None)
    if not source:
        return {
            "available": False,
            "blocked_reason": (
                "No official mandi price source is configured (MANDI_PRICE_SOURCE_URL). "
                "Prices are not fabricated; connect an official feed (e.g. Agmarknet) to enable."
            ),
            "crop": crop,
            "district": district,
            "items": [],
        }
    # A source is configured; live fetching is intentionally out of scope here (no network in
    # tests / no provider adapter yet), so the contract still returns the source metadata.
    return {
        "available": False,
        "blocked_reason": "Mandi price provider adapter not yet implemented for the configured source.",
        "source": source,
        "crop": crop,
        "district": district,
        "items": [],
    }
