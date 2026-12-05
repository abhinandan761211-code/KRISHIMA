"""Dashboard, sales reports, customers and recorded payments, scoped to one shop.

Two questions, two answers — never one blurred number:

* **Order value** — what the shop has sold. Counted when an order is a *sale*
  (:func:`app.core.storefront.is_sale`) and dated by ``confirmed_at``. A request that was
  never accepted is not revenue; a cancelled order returns to not-revenue; a declined one
  never was. This is the number a shop reconciles stock against.
* **Payments received** — what money actually arrived, from ``shop_order_payments``, dated
  by ``received_at``. An order can be confirmed and unpaid (value > payments) or, after a
  deposit, part-paid. Recording a payment is bookkeeping, not settlement: the platform moves
  no money and this module has no payout, refund or reconciliation concepts.

Every function takes ``shop_id`` and filters on it. There is no path here that reads another
shop's orders by accident, and customer figures are computed from the orders of *this* shop
only.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.storefront import (
    PaymentMode,
    is_sale,
    today as stock_today,
)
from app.models.shop import (
    Shop,
    ShopOrder,
    ShopOrderPayment,
    ShopProduct,
)
from app.models.user import User
from app.services import batches as inventory
from app.services import product_batches
from app.services.shop import read_products_batched

MONEY = Decimal("0.00")


def _bad_request(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=detail)


def money(value: Decimal | None) -> Decimal:
    return (value or MONEY).quantize(Decimal("0.01"))


def _as_datetime(day: date) -> datetime:
    """Midnight of ``day`` is where a reporting window starts.

    Times are stored as ``TIMESTAMPTZ``; the comparison is done in the database against this
    instant, so it is inclusive of the whole start day for any server timezone offset within
    ±12h — enough for India (UTC+05:30) and the districts this app serves.
    """
    return datetime.combine(day, datetime.min.time(), tzinfo=UTC)


def _window(start: date, end: date) -> tuple[datetime, datetime]:
    """``[start 00:00, end 00:00)`` — ``end`` is exclusive, so days never double-count."""
    return _as_datetime(start), _as_datetime(end)


# --- dashboard -------------------------------------------------------------------


def dashboard(db: Session, shop: Shop, *, window_days: int = 30, list_size: int = 10) -> dict:
    current = stock_today()
    shop_id = shop.id

    # Order counts by status, for this shop only.
    counts = {
        row[0]: int(row[1])
        for row in db.execute(
            select(ShopOrder.status, func.count(ShopOrder.id))
            .where(ShopOrder.shop_id == shop_id)
            .group_by(ShopOrder.status)
        ).all()
    }
    # Actionable is method-aware: a requested pickup or delivery order both wait on the shop.
    actionable_stmt = (
        select(ShopOrder)
        .where(
            ShopOrder.shop_id == shop_id,
            ShopOrder.status == "requested",
        )
        .order_by(ShopOrder.created_at.asc(), ShopOrder.id.asc())
        .limit(list_size)
    )
    actionable_orders = list(db.scalars(actionable_stmt).all())
    farmer_names = dict(
        db.execute(
            select(User.id, User.name).where(
                User.id.in_({o.farmer_id for o in actionable_orders})
            )
        ).all()
    )
    awaiting_count = int(
        db.scalar(
            select(func.count(ShopOrder.id)).where(
                ShopOrder.shop_id == shop_id, ShopOrder.status == "requested"
            )
        )
        or 0
    )

    # Today's sales value = confirmed sales dated today (the report's rule, one-day window).
    day_start, day_end = _window(current, current + timedelta(days=1))
    today_sales = list(
        db.scalars(
            select(ShopOrder).where(
                ShopOrder.shop_id == shop_id,
                ShopOrder.confirmed_at.is_not(None),
                ShopOrder.confirmed_at >= day_start,
                ShopOrder.confirmed_at < day_end,
            )
        ).all()
    )
    today_sales = [o for o in today_sales if is_sale(o.fulfilment, o.status)]
    today_payments = money(
        db.scalar(
            select(func.coalesce(func.sum(ShopOrderPayment.amount), 0)).where(
                ShopOrderPayment.shop_id == shop_id,
                ShopOrderPayment.received_at >= day_start,
                ShopOrderPayment.received_at < day_end,
            )
        )
    )

    # Products and their sellable stock.
    products = list(db.scalars(select(ShopProduct).where(ShopProduct.shop_id == shop_id)).all())
    rows = {row["id"]: row for row in read_products_batched(db, products)}
    low = [p for p in products if rows[p.id]["low_stock"]]
    out = [p for p in products if not rows[p.id]["in_stock"]]
    expired_total = sum(rows[p.id]["expired_units"] for p in products)

    expiring = product_batches.expiring_batches(db, shop_id, window_days=window_days)

    return {
        "shop_id": shop_id,
        "as_of": current,
        "counts": {
            "awaiting_action": awaiting_count,
            "requested": counts.get("requested", 0),
            "confirmed": counts.get("confirmed", 0),
            "today_orders": len(today_sales),
            "today_order_value": money(sum((o.total_amount for o in today_sales), MONEY)),
            "today_payments": today_payments,
            "products_total": len(products),
            "products_published": sum(1 for p in products if p.status == "published"),
            "low_stock_count": len(low),
            "out_of_stock_count": len(out),
            "expiring_soon_count": len(expiring),
            "expired_units": expired_total,
            "sellable_units": (
                inventory.sellable_total(db, shop_id, current)
            ),
        },
        "awaiting_action": [
            {
                "id": o.id,
                "farmer_name": farmer_names.get(o.farmer_id),
                "product_name": o.product_name,
                "quantity_units": o.quantity_units,
                "unit_label": o.unit_label,
                "total_amount": money(o.total_amount),
                "status": o.status,
                "fulfilment": o.fulfilment,
                "delivery_status": o.delivery_status,
                "created_at": o.created_at,
            }
            for o in actionable_orders
        ],
        "low_stock": [
            {
                "id": p.id,
                "name": p.name,
                "category": p.category,
                "unit_label": p.unit_label,
                "sellable_units": rows[p.id]["sellable_units"],
                "low_stock_threshold": p.low_stock_threshold,
                "batch_count": rows[p.id]["batch_count"],
                "expired_units": rows[p.id]["expired_units"],
                "next_expiry_date": rows[p.id]["next_expiry_date"],
            }
            for p in low
        ],
        "expiring": [
            {
                "batch_id": batch.id,
                "product_id": product.id,
                "product_name": product.name,
                "unit_label": product.unit_label,
                "batch_number": batch.batch_number,
                "expiry_date": batch.expiry_date,
                "units": batch.units,
                "expired": days_left < 0,
                "days_left": days_left,
            }
            for batch, product, days_left in expiring
        ],
    }


# --- sales report ----------------------------------------------------------------


GRANULARITIES = ("day", "month", "year")


def _bucket_key(day: date, granularity: str) -> str:
    if granularity == "day":
        return day.isoformat()
    if granularity == "month":
        return f"{day.year:04d}-{day.month:02d}"
    return f"{day.year:04d}"


def _bucket_bounds(key: str, granularity: str) -> tuple[date, date]:
    if granularity == "day":
        start = date.fromisoformat(key)
        return start, start + timedelta(days=1)
    if granularity == "month":
        start = date.fromisoformat(f"{key}-01")
        end = date(start.year + (start.month == 12), 1 if start.month == 12 else start.month + 1, 1)
        return start, end
    start = date(int(key), 1, 1)
    return start, date(start.year + 1, 1, 1)


def previous_bucket(key: str, granularity: str) -> str:
    start, _ = _bucket_bounds(key, granularity)
    if granularity == "month":
        prev = start - timedelta(days=1)
        return _bucket_key(prev, "month")
    if granularity == "year":
        return f"{start.year - 1:04d}"
    return _bucket_key(start - timedelta(days=1), "day")


def next_bucket(key: str, granularity: str) -> str:
    _, end = _bucket_bounds(key, granularity)
    return _bucket_key(end, granularity)


def _all_keys(start: date, end: date, granularity: str) -> list[str]:
    """Every bucket intersecting ``[start, end)``, including empty ones (a flat line matters)."""
    keys: list[str] = []
    cursor = start
    while cursor < end:
        key = _bucket_key(cursor, granularity)
        if not keys or keys[-1] != key:
            keys.append(key)
        if granularity == "day":
            cursor += timedelta(days=1)
        elif granularity == "month":
            cursor = _bucket_bounds(key, "month")[1]
        else:
            cursor = date(cursor.year + 1, 1, 1)
    return keys


def check_range(start: date, end: date) -> None:
    if end <= start:
        raise _bad_request("end must be after start")
    if (end - start).days > 366 * 5:
        raise _bad_request("report range is limited to 5 years")


def sales_report(
    db: Session, shop: Shop, *, start: date, end: date, granularity: str
) -> dict:
    """Dated order value and recorded payments, bucketed — see the module docstring."""
    if granularity not in GRANULARITIES:
        raise _bad_request("granularity must be day, month or year")
    check_range(start, end)
    shop_id = shop.id

    range_start, range_end = _window(start, end)
    orders = list(
        db.scalars(
            select(ShopOrder).where(ShopOrder.shop_id == shop_id)
        ).all()
    )
    payments = list(
        db.scalars(
            select(ShopOrderPayment).where(
                ShopOrderPayment.shop_id == shop_id,
                ShopOrderPayment.received_at >= range_start,
                ShopOrderPayment.received_at < range_end,
            )
        ).all()
    )

    buckets: dict[str, dict] = {
        key: {
            "key": key,
            "label": _label(key, granularity),
            "start": _bucket_bounds(key, granularity)[0],
            "end": _bucket_bounds(key, granularity)[1],
            "orders": 0,
            "units": 0,
            "order_value": MONEY,
            "payments_received": MONEY,
        }
        for key in _all_keys(start, end, granularity)
    }
    if granularity == "day" and start == end - timedelta(days=1):
        # Single-day window: keep the one bucket even if the loop above skipped edges.
        buckets.setdefault(
            start.isoformat(), _empty_bucket(start.isoformat(), granularity)
        )

    requested = cancelled = declined = 0
    outside = 0
    total_value = MONEY
    total_units = 0
    sale_orders = 0
    for order in orders:
        created = order.created_at.date() if order.created_at else None
        placed_in_range = created is not None and start <= created < end
        if order.status == "requested" and placed_in_range:
            requested += 1
        if order.status == "cancelled" and placed_in_range:
            cancelled += 1
        if order.status == "declined" and placed_in_range:
            declined += 1
        if not is_sale(order.fulfilment, order.status):
            continue
        if order.confirmed_at is None:  # pragma: no cover - a sale is always confirmed
            continue
        confirmed = order.confirmed_at.date()
        in_range = start <= confirmed < end
        if placed_in_range and not in_range:
            outside += 1
        if not in_range:
            continue
        key = _bucket_key(confirmed, granularity)
        bucket = buckets.get(key)
        if bucket is None:  # a bucket entirely outside the requested window
            continue
        bucket["orders"] += 1
        bucket["units"] += order.quantity_units
        bucket["order_value"] += order.total_amount
        total_value += order.total_amount
        total_units += order.quantity_units
        sale_orders += 1

    total_payments = MONEY
    for payment in payments:
        key = _bucket_key(payment.received_at.date(), granularity)
        bucket = buckets.get(key)
        if bucket is not None:
            bucket["payments_received"] += payment.amount
        total_payments += payment.amount

    ordered = [buckets[key] for key in sorted(buckets)]
    for bucket in ordered:
        bucket["order_value"] = money(bucket["order_value"])
        bucket["payments_received"] = money(bucket["payments_received"])

    return {
        "shop_id": shop_id,
        "granularity": granularity,
        "start": start,
        "end": end,
        "order_value": money(total_value),
        "payments_received": money(total_payments),
        "orders": sale_orders,
        "units": total_units,
        "average_order_value": money(total_value / sale_orders) if sale_orders else MONEY,
        "requested_orders": requested,
        "cancelled_orders": cancelled,
        "declined_orders": declined,
        "sales_confirmed_outside_range": outside,
        "buckets": ordered,
    }


def _empty_bucket(key: str, granularity: str) -> dict:
    start, end = _bucket_bounds(key, granularity)
    return {
        "key": key,
        "label": _label(key, granularity),
        "start": start,
        "end": end,
        "orders": 0,
        "units": 0,
        "order_value": MONEY,
        "payments_received": MONEY,
    }


def _label(key: str, granularity: str) -> str:
    if granularity == "day":
        return date.fromisoformat(key).strftime("%d %b %Y")
    if granularity == "month":
        return date.fromisoformat(f"{key}-01").strftime("%b %Y")
    return key


# --- customers -------------------------------------------------------------------


def _customer_aggregates(db: Session, shop_id: int) -> dict[int, dict]:
    """Per-customer totals from **this shop's** orders and payments, in three queries."""
    orders = list(
        db.scalars(
            select(ShopOrder)
            .where(ShopOrder.shop_id == shop_id)
            .order_by(ShopOrder.created_at.desc())
        ).all()
    )
    payments = {
        order_id: total
        for order_id, total in db.execute(
            select(ShopOrderPayment.order_id, func.sum(ShopOrderPayment.amount))
            .where(ShopOrderPayment.shop_id == shop_id)
            .group_by(ShopOrderPayment.order_id)
        ).all()
    }
    names = dict(
        db.execute(
            select(User.id, User.name).where(
                User.id.in_({o.farmer_id for o in orders})
            )
        ).all()
    )
    summary: dict[int, dict] = {}
    for order in orders:
        entry = summary.setdefault(
            order.farmer_id,
            {
                "farmer_id": order.farmer_id,
                "name": names.get(order.farmer_id, ""),
                "last_order_at": order.created_at,
                "first_order_at": order.created_at,
                "sales_orders": 0,
                "total_value": MONEY,
                "units": 0,
                "payments_recorded": MONEY,
            },
        )
        # Orders arrive newest-first, so the first seen is the latest and the last seen is
        # the earliest.
        if order.created_at > entry["last_order_at"]:
            entry["last_order_at"] = order.created_at
        if order.created_at < entry["first_order_at"]:
            entry["first_order_at"] = order.created_at
        if is_sale(order.fulfilment, order.status):
            entry["sales_orders"] += 1
            entry["total_value"] += order.total_amount
            entry["units"] += order.quantity_units
        # Payments count regardless of status: money received is money received.
        entry["payments_recorded"] += payments.get(order.id, MONEY)
    for entry in summary.values():
        entry["total_value"] = money(entry["total_value"])
        entry["payments_recorded"] = money(entry["payments_recorded"])
        entry["outstanding"] = money(
            max(entry["total_value"] - entry["payments_recorded"], MONEY)
        )
    return summary


def customers(
    db: Session, shop: Shop, *, search: str | None, limit: int, offset: int
) -> tuple[list[dict], int]:
    rows = list(_customer_aggregates(db, shop.id).values())
    if search:
        needle = search.strip().lower()
        rows = [r for r in rows if needle in (r["name"] or "").lower()]
    rows.sort(key=lambda r: r["last_order_at"], reverse=True)
    return rows[offset : offset + limit], len(rows)


def customer_history(
    db: Session,
    shop: Shop,
    farmer_id: int,
    *,
    include_requests: bool,
    limit: int,
    offset: int,
) -> dict | None:
    """One customer's orders **at this shop**. A customer of another shop is not found."""
    summary = _customer_aggregates(db, shop.id).get(farmer_id)
    if summary is None:
        return None
    stmt = select(ShopOrder).where(
        ShopOrder.shop_id == shop.id, ShopOrder.farmer_id == farmer_id
    )
    if not include_requests:
        stmt = stmt.where(ShopOrder.status.in_(("confirmed", "collected")))
    orders = list(
        db.scalars(
            stmt.order_by(ShopOrder.created_at.desc(), ShopOrder.id.desc())
            .limit(limit)
            .offset(offset)
        ).all()
    )
    return {
        "farmer_id": farmer_id,
        "name": summary["name"],
        "summary": summary,
        "orders": orders,
        "page": offset // limit + 1 if limit else 1,
        "limit": limit,
    }


# --- recorded payments -------------------------------------------------------------


def record_payment(
    db: Session,
    retailer: User,
    shop: Shop,
    order_id: int,
    *,
    amount: Decimal,
    method: PaymentMode,
    reference: str | None,
    received_at: datetime | None,
    note: str | None,
) -> ShopOrderPayment:
    """Record a receipt against one of this shop's orders."""
    order = db.scalars(
        select(ShopOrder).where(
            ShopOrder.id == order_id, ShopOrder.shop_id == shop.id
        )
    ).first()
    if order is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Order not found")
    if order.status in ("requested", "declined", "cancelled"):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail=f"A {order.status} order cannot take a payment",
        )
    payment = ShopOrderPayment(
        order_id=order.id,
        shop_id=shop.id,
        amount=money(amount),
        method=method.value if isinstance(method, PaymentMode) else str(method),
        reference=reference or None,
        received_at=received_at or datetime.now(UTC),
        recorded_by_id=retailer.id,
        note=note or None,
    )
    db.add(payment)
    db.flush()
    return payment


def order_payments(db: Session, shop: Shop, order_id: int) -> dict:
    order = db.scalars(
        select(ShopOrder).where(ShopOrder.id == order_id, ShopOrder.shop_id == shop.id)
    ).first()
    if order is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Order not found")
    payments = list(
        db.scalars(
            select(ShopOrderPayment)
            .where(ShopOrderPayment.order_id == order.id)
            .order_by(ShopOrderPayment.received_at.asc(), ShopOrderPayment.id.asc())
        ).all()
    )
    received = money(sum((p.amount for p in payments), MONEY))
    return {
        "order_id": order.id,
        "order_total": money(order.total_amount),
        "payments": payments,
        "received": received,
        "outstanding": money(max(order.total_amount - received, MONEY)),
    }


__all__ = [
    "GRANULARITIES",
    "check_range",
    "customer_history",
    "customers",
    "dashboard",
    "next_bucket",
    "order_payments",
    "previous_bucket",
    "record_payment",
    "sales_report",
]
