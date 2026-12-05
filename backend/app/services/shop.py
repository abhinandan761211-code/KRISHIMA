"""Shop and product services (Phase 24).

Everything a retailer owns funnels through :func:`shop_of` / :func:`owned_product`, so the
ownership rule — one shop per retailer, and only that retailer may change its products — is
written once. A shop or product the caller does not own is reported as **404**, never 403, so
an id is never confirmed to a stranger. That matches the rest of the API.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from fastapi import HTTPException, status
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.crops import SUPPORTED_DISTRICTS, normalize_district
from app.core.shop import (
    MAX_LOW_STOCK_THRESHOLD,
    MAX_PRICE_PER_UNIT,
    MAX_STOCK_UNITS,
    PUBLIC_PRODUCT_STATUSES,
    ProductCategory,
    ProductStatus,
    comparable_unit_price,
    is_low_stock,
    is_out_of_stock,
    normalise_price,
)
from app.models.shop import (
    Shop,
    ShopOrder,
    ShopOrderAllocation,
    ShopOrderPriceRevision,
    ShopProduct,
    ShopProductBatch,
)
from app.models.user import User
from app.services import batches as stock
from app.services import notifications
from app.core.roles import Role
from app.core.storefront import (
    FulfilmentMethod,
    OrderAction,
    PaymentMode,
    actions_for,
    is_allowed,
    today as stock_today,
)
from app.core.shop_order import (
    CANCELLABLE_STATUSES,
    MAX_ORDER_UNITS,
    DeliveryStatus,
    ShopOrderStatus,
    is_reserved,
)


def _not_found(what: str = "Product") -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, detail=f"{what} not found")


def _conflict(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, detail=detail)


def _unprocessable(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=detail)


# --- validation shared with the schema layer ---------------------------------


def check_price(price: Decimal) -> Decimal:
    if price <= 0:
        raise _unprocessable("price_per_unit must be greater than zero")
    if price > MAX_PRICE_PER_UNIT:
        raise _unprocessable(f"price_per_unit exceeds maximum of {MAX_PRICE_PER_UNIT}")
    if price.as_tuple().exponent < -2:  # type: ignore[operator]
        # Allow values that merely carry trailing zeros ("450.000") but not real sub-paise.
        if price != normalise_price(price):
            raise _unprocessable("price_per_unit supports at most 2 decimal places")
    return normalise_price(price)


def check_stock(stock_units: int) -> int:
    if not isinstance(stock_units, int) or isinstance(stock_units, bool):
        raise _unprocessable("stock is counted in whole selling units")
    if stock_units < 0:
        raise _unprocessable("stock cannot be negative")
    if stock_units > MAX_STOCK_UNITS:
        raise _unprocessable(f"stock exceeds maximum of {MAX_STOCK_UNITS} units")
    return stock_units


def check_low_stock_threshold(threshold: int | None) -> int | None:
    """An optional whole-unit alert level; ``None`` disables it, ``0`` alerts only at zero."""
    if threshold is None:
        return None
    if not isinstance(threshold, int) or isinstance(threshold, bool):
        raise _unprocessable("low_stock_threshold is counted in whole selling units")
    if threshold < 0:
        raise _unprocessable("low_stock_threshold cannot be negative")
    if threshold > MAX_LOW_STOCK_THRESHOLD:
        raise _unprocessable(
            f"low_stock_threshold exceeds maximum of {MAX_LOW_STOCK_THRESHOLD} units"
        )
    return threshold


def check_district(district: str) -> str:
    normalised = normalize_district(district)
    if normalised not in SUPPORTED_DISTRICTS:
        raise _unprocessable(
            f"unsupported district {district!r}; see GET /api/v1/listings/districts"
        )
    return normalised


def check_payment(
    mode: PaymentMode | str | None, reference: str | None
) -> tuple[str | None, str | None]:
    """A payment reference only makes sense with a mode that uses one."""
    if mode is None:
        if reference:
            raise _unprocessable("payment_reference needs a payment_mode")
        return None, None
    value = mode.value if isinstance(mode, PaymentMode) else str(mode)
    if value not in {m.value for m in PaymentMode}:
        raise _unprocessable(f"payment_mode must be one of: {', '.join(m.value for m in PaymentMode)}")
    return value, reference or None


# --- shop --------------------------------------------------------------------


def shop_of(db: Session, owner: User) -> Shop | None:
    return db.scalars(select(Shop).where(Shop.owner_id == owner.id)).first()


def get_shop_or_404(db: Session, shop_id: int) -> Shop:
    shop = db.get(Shop, shop_id)
    if shop is None:
        raise _not_found("Shop")
    return shop


def owned_shop(db: Session, owner: User, shop_id: int) -> Shop:
    """One of the caller's own shops. Someone else's is a 404, never a 403."""
    shop = get_shop_or_404(db, shop_id)
    if shop.owner_id != owner.id:
        raise _not_found("Shop")
    return shop


def my_shop_or_404(db: Session, owner: User) -> Shop:
    shop = shop_of(db, owner)
    if shop is None:
        raise _not_found("Shop")
    return shop


def product_count(db: Session, shop_id: int) -> int:
    return int(
        db.scalar(select(func.count()).select_from(ShopProduct).where(ShopProduct.shop_id == shop_id))
        or 0
    )


def select_shop_products(shop_id: int):
    """Every product in one shop, newest first — the owner's view, paused ones included."""
    return (
        select(ShopProduct)
        .where(ShopProduct.shop_id == shop_id)
        .order_by(ShopProduct.created_at.desc(), ShopProduct.id.desc())
    )


def create_shop(
    db: Session,
    owner: User,
    *,
    name: str,
    district: str,
    description: str | None,
    address: str | None = None,
    latitude: Decimal | None = None,
    longitude: Decimal | None = None,
    contact_phone: str | None = None,
    opening_hours: dict | None = None,
    opening_hours_note: str | None = None,
    payment_mode: PaymentMode | str | None = None,
    payment_reference: str | None = None,
) -> Shop:
    existing = shop_of(db, owner)
    if existing is not None:
        raise _conflict(
            "You already have a shop. Edit it instead of creating another."
        )
    mode, reference = check_payment(payment_mode, payment_reference)
    shop = Shop(
        owner_id=owner.id,
        name=name.strip(),
        district=check_district(district),
        description=description or None,
        address=address or None,
        latitude=latitude,
        longitude=longitude,
        contact_phone=contact_phone or None,
        opening_hours=opening_hours or None,
        opening_hours_note=opening_hours_note or None,
        payment_mode=mode,
        payment_reference=reference,
        # Phase 1 has no reviewer: a shop starts — and stays — unverified.
    )
    db.add(shop)
    try:
        db.flush()
    except IntegrityError:
        # The unique owner_id is the last word if two creates race.
        db.rollback()
        raise _conflict("You already have a shop. Edit it instead of creating another.")
    return shop


def update_shop(
    db: Session,
    owner: User,
    shop_id: int,
    *,
    name: str,
    district: str,
    description: str | None,
    address: str | None = None,
    latitude: Decimal | None = None,
    longitude: Decimal | None = None,
    contact_phone: str | None = None,
    opening_hours: dict | None = None,
    opening_hours_note: str | None = None,
    payment_mode: PaymentMode | str | None = None,
    payment_reference: str | None = None,
) -> Shop:
    shop = owned_shop(db, owner, shop_id)
    mode, reference = check_payment(payment_mode, payment_reference)
    shop.name = name.strip()
    shop.district = check_district(district)
    shop.description = description or None
    shop.address = address or None
    shop.latitude = latitude
    shop.longitude = longitude
    shop.contact_phone = contact_phone or None
    shop.opening_hours = opening_hours or None
    shop.opening_hours_note = opening_hours_note or None
    shop.payment_mode = mode
    shop.payment_reference = reference
    # Products carry a copy of the district for catalog filtering; keep them together.
    db.execute(
        update(ShopProduct)
        .where(ShopProduct.shop_id == shop.id)
        .values(district=shop.district)
    )
    db.flush()
    return shop


# --- products ----------------------------------------------------------------


def owned_product(db: Session, owner: User, product_id: int) -> ShopProduct:
    product = db.get(ShopProduct, product_id)
    if product is None:
        raise _not_found()
    shop = db.get(Shop, product.shop_id)
    if shop is None or shop.owner_id != owner.id:
        # Never confirm that someone else's product exists.
        raise _not_found()
    return product


def list_owned_products(
    db: Session,
    owner: User,
    *,
    status_filter: str | None,
    low_stock: bool,
    limit: int,
    offset: int,
) -> tuple[list[ShopProduct], int]:
    """The owner's products. ``low_stock`` uses the *sellable* quantity, batches included.

    The Phase-24 SQL filter compared ``stock_units`` \u2014 the untracked pool only. The rule the
    API reports, the alert fires on and the dashboard counts is now
    ``pool + non-expired batch units <= threshold``, so the filter is computed the same way,
    in Python over one page-sized pass, rather than re-implementing the batch sum in a second
    dialect of SQL that could drift.
    """
    shop = my_shop_or_404(db, owner)
    stmt = select(ShopProduct).where(ShopProduct.shop_id == shop.id)
    if status_filter is not None:
        stmt = stmt.where(ShopProduct.status == status_filter)
    if not low_stock:
        total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
        items = list(
            db.scalars(
                stmt.order_by(ShopProduct.created_at.desc(), ShopProduct.id.desc())
                .limit(limit)
                .offset(offset)
            ).all()
        )
        return items, total

    current = stock_today()
    candidates = list(
        db.scalars(
            stmt.where(
                ShopProduct.status == ProductStatus.PUBLISHED.value,
                ShopProduct.low_stock_threshold.is_not(None),
            ).order_by(ShopProduct.created_at.desc(), ShopProduct.id.desc())
        ).all()
    )
    batch_units = stock.sellable_units_map(db, [p.id for p in candidates], current)
    low = [
        p
        for p in candidates
        if is_low_stock(p.stock_units + batch_units.get(p.id, 0), p.low_stock_threshold)
    ]
    return low[offset : offset + limit], len(low)


def create_product(
    db: Session,
    owner: User,
    *,
    name: str,
    price_per_unit: Decimal,
    unit_label: str,
    stock_units: int,
    category: ProductCategory,
    description: str | None,
    low_stock_threshold: int | None = None,
) -> ShopProduct:
    shop = my_shop_or_404(db, owner)
    product = ShopProduct(
        shop_id=shop.id,
        district=shop.district,
        category=category.value,
        name=name.strip(),
        price_per_unit=check_price(price_per_unit),
        unit_label=unit_label.strip(),
        stock_units=check_stock(stock_units),
        low_stock_threshold=check_low_stock_threshold(low_stock_threshold),
        # A new product is visible immediately; pausing is an explicit action.
        status=ProductStatus.PUBLISHED.value,
        description=description or None,
    )
    db.add(product)
    db.flush()
    return product


def _lock_owned_product(db: Session, owner: User, product_id: int) -> ShopProduct:
    """Ownership check that also takes the row lock, for a read-then-write stock edit."""
    product = db.scalars(
        select(ShopProduct).where(ShopProduct.id == product_id).with_for_update()
    ).first()
    if product is None:
        raise _not_found()
    shop = db.get(Shop, product.shop_id)
    if shop is None or shop.owner_id != owner.id:
        raise _not_found()
    return product


def update_product(
    db: Session,
    owner: User,
    product_id: int,
    *,
    name: str,
    price_per_unit: Decimal,
    unit_label: str,
    stock_units: int,
    category: ProductCategory,
    description: str | None,
    low_stock_threshold: int | None = None,
) -> ShopProduct:
    # Locked, so the before/after comparison below cannot race a confirmation on the same row.
    product = _lock_owned_product(db, owner, product_id)
    was_low = _is_published_low(product)

    product.name = name.strip()
    product.price_per_unit = check_price(price_per_unit)
    product.unit_label = unit_label.strip()
    product.stock_units = check_stock(stock_units)
    product.category = category.value
    product.description = description or None
    product.low_stock_threshold = check_low_stock_threshold(low_stock_threshold)
    db.flush()

    # The locked before/after read is the transition: a real fall from above the threshold to
    # at/below it alerts once; a drop while already low, a restock, or any non-stock edit
    # does not, because the product was not above on entry.
    if not was_low and _is_published_low(product):
        shop = db.get(Shop, product.shop_id)
        if shop is not None:  # pragma: no cover - FK guarantees it
            notifications.notify_low_stock(db, product, retailer_id=shop.owner_id)
    return product


def set_status(db: Session, owner: User, product_id: int, new_status: ProductStatus) -> ShopProduct:
    """Publish or pause. Pausing is a visibility change only — the product and its stock stay."""
    product = owned_product(db, owner, product_id)
    product.status = new_status.value
    db.flush()
    return product


# --- catalog (farmers) -------------------------------------------------------


def browse_products(
    db: Session,
    *,
    district: str | None,
    limit: int,
    offset: int,
    category: str | None = None,
    search: str | None = None,
    max_price_per_unit: Decimal | None = None,
) -> tuple[list[tuple[ShopProduct, str]], int]:
    """Published products only, optionally one district/category/price range. Zero stock is listed.

    The shop's name comes back with each row so the catalog can say who sells it, in one
    query rather than one per product.
    """
    stmt = (
        select(ShopProduct, Shop.name)
        .join(Shop, Shop.id == ShopProduct.shop_id)
        .where(ShopProduct.status.in_(PUBLIC_PRODUCT_STATUSES))
    )
    if district:
        stmt = stmt.where(ShopProduct.district == check_district(district))
    if category:
        stmt = stmt.where(ShopProduct.category == category)
    if search:
        needle = f"%{search.strip().lower()}%"
        stmt = stmt.where(func.lower(ShopProduct.name).like(needle))
    if max_price_per_unit is not None:
        stmt = stmt.where(ShopProduct.price_per_unit <= max_price_per_unit)
    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = list(
        db.execute(
            stmt.order_by(ShopProduct.created_at.desc(), ShopProduct.id.desc())
            .limit(limit)
            .offset(offset)
        ).all()
    )
    return [(product, shop_name) for product, shop_name in rows], total


def read_product(product: ShopProduct, shop_name: str | None = None) -> dict:
    """A product as the API shows it, with the derived display fields.

    ``sellable_units`` is what ordering, low-stock and the dashboard use. Without batch data
    in hand it equals ``stock_units`` \u2014 which is exactly true for a product with no batches,
    and callers that have loaded mixtures must pass the totals via :func:`read_product_batched`.
    """
    unit_price = comparable_unit_price(Decimal(product.price_per_unit), product.unit_label)
    sellable = product.stock_units
    published = product.status == ProductStatus.PUBLISHED.value
    return {
        "id": product.id,
        "shop_id": product.shop_id,
        "district": product.district,
        "category": product.category,
        "name": product.name,
        "price_per_unit": product.price_per_unit,
        "unit_label": product.unit_label,
        "stock_units": product.stock_units,
        "low_stock_threshold": product.low_stock_threshold,
        "status": product.status,
        "description": product.description,
        "created_at": product.created_at,
        "updated_at": product.updated_at,
        # Sellable stock is what "out of stock" means now; expired batches do not count.
        "in_stock": not is_out_of_stock(sellable),
        "low_stock": published
        and is_low_stock(sellable, product.low_stock_threshold),
        "shop_name": shop_name,
        "unit_price_base_unit": unit_price.base_unit if unit_price else None,
        "unit_price_amount": unit_price.amount if unit_price else None,
        "batch_count": 0,
        "batch_units": 0,
        "expired_units": 0,
        "sellable_units": sellable,
        "next_expiry_date": None,
    }


def read_products_batched(
    db: Session, products: list[ShopProduct], shop_names: dict[int, str] | None = None
) -> list[dict]:
    """Read a page of products with batch-aware stock fields, in three queries total.

    One for sellable batch units, one for expired units and one for the soonest expiry per
    product \u2014 never one per product.
    """
    if not products:
        return []
    current = stock_today()
    ids = [p.id for p in products]
    batch_units = stock.sellable_units_map(db, ids, current)
    expired_units = stock.expired_units_map(db, ids, current)
    counts: dict[int, int] = {}
    next_expiry: dict[int, object] = {}
    for product_id, count, earliest in db.execute(
        select(
            ShopProductBatch.product_id,
            func.count(ShopProductBatch.id),
            func.min(ShopProductBatch.expiry_date),
        )
        .where(
            ShopProductBatch.product_id.in_(ids),
            ShopProductBatch.units > 0,
            ShopProductBatch.expiry_date.is_not(None),
            ShopProductBatch.expiry_date >= current,
        )
        .group_by(ShopProductBatch.product_id)
    ).all():
        counts[product_id] = int(count)
        next_expiry[product_id] = earliest
    rows = []
    for product in products:
        row = read_product(product, (shop_names or {}).get(product.shop_id))
        batch_total = batch_units.get(product.id, 0)
        row.update(
            batch_count=counts.get(product.id, 0),
            batch_units=batch_total,
            expired_units=expired_units.get(product.id, 0),
            sellable_units=product.stock_units + batch_total,
            next_expiry_date=next_expiry.get(product.id),
            in_stock=not is_out_of_stock(product.stock_units + batch_total),
            low_stock=product.status == ProductStatus.PUBLISHED.value
            and is_low_stock(product.stock_units + batch_total, product.low_stock_threshold),
        )
        rows.append(row)
    return rows
# --- shop orders (Phase 25) ----------------------------------------------------
#
# A shop order sells whole selling units of one product. Two mechanics are reused from crop
# orders, deliberately:
#
# * the ``(farmer_id, idempotency_key)`` unique constraint turns a retried request into the
#   original order (a 200, not a second row);
# * stock moves by a single conditional ``UPDATE ... WHERE stock_units >= :n``. That one
#   statement is what makes competing confirmations safe: the row lock serialises them, and
#   the loser matches no row and sees ``rowcount == 0``.
#
# Only a **confirmed** order holds stock. A request reserves nothing, so units stay visible in
# the catalog until the shop owner agrees. Cancelling a confirmed order puts them back exactly
# once — the guarded ``UPDATE ... WHERE status = 'confirmed'`` is the "exactly once".


def _order_conflict(detail: str) -> HTTPException:
    return _conflict(detail)


def order_for_key(db: Session, farmer: User, key: str | None) -> ShopOrder | None:
    if key is None:
        return None
    return db.scalars(
        select(ShopOrder).where(
            ShopOrder.farmer_id == farmer.id, ShopOrder.idempotency_key == key
        )
    ).first()


def get_shop_order_or_404(db: Session, order_id: int) -> ShopOrder:
    order = db.get(ShopOrder, order_id)
    if order is None:
        raise _not_found("Order")
    return order


def _as_farmer_or_retailer(order: ShopOrder, user: User) -> str:
    """Which side of the order the caller is. Anyone else is a 404."""
    if order.farmer_id == user.id:
        return "farmer"
    if order.retailer_id == user.id:
        return "retailer"
    raise _not_found("Order")


def visible_order(db: Session, user: User, order_id: int) -> tuple[ShopOrder, str]:
    order = get_shop_order_or_404(db, order_id)
    return order, _as_farmer_or_retailer(order, user)


def request_order(
    db: Session,
    farmer: User,
    *,
    product_id: int,
    quantity_units: int,
    note: str | None,
    idempotency_key: str | None,
    delivery_requested: bool = False,
    fulfilment: str | None = None,
) -> tuple[ShopOrder, bool]:
    """Farmer asks for units. Returns ``(order, created)``; an identical retry returns 200.

    ``fulfilment`` is ``pickup`` or ``delivery``. ``delivery_requested`` is the Phase-25
    spelling and is honoured when ``fulfilment`` is omitted, so old clients keep their
    meaning: omitted means pickup, ``true`` means delivery.
    """
    # A retry must be answered before anything else — even if the product has since paused.
    existing = order_for_key(db, farmer, idempotency_key)
    if existing is not None:
        return existing, False

    method = fulfilment or (
        FulfilmentMethod.DELIVERY.value if delivery_requested else FulfilmentMethod.PICKUP.value
    )

    product = db.get(ShopProduct, product_id)
    if product is None:
        raise _not_found()
    # Race window on the same key: the other request may have just committed.
    existing = order_for_key(db, farmer, idempotency_key)
    if existing is not None:
        return existing, False

    if product.status != ProductStatus.PUBLISHED.value:
        raise _order_conflict("This product is not published, so it cannot be ordered")
    if quantity_units <= 0:
        raise _unprocessable("quantity must be greater than zero")
    if quantity_units > MAX_ORDER_UNITS:
        raise _unprocessable(f"quantity exceeds maximum of {MAX_ORDER_UNITS} units")
    # Informational only — stock is not reserved until the shop owner confirms. Sellable
    # stock spans batches; expired units are excluded, so an order can never "pass" on stock
    # that cannot legally be sold.
    sellable = product.stock_units + stock.sellable_units_map(
        db, [product.id], stock_today()
    ).get(product.id, 0)
    if quantity_units > sellable:
        raise _order_conflict(
            f"Only {sellable} {product.unit_label} in stock"
        )

    shop = db.get(Shop, product.shop_id)
    if shop is None:  # pragma: no cover - FK guarantees it
        raise _not_found("Shop")

    price = normalise_price(Decimal(product.price_per_unit))
    # The total is computed here, never taken from the client.
    total = normalise_price(price * quantity_units)

    order = ShopOrder(
        product_id=product.id,
        shop_id=shop.id,
        retailer_id=shop.owner_id,
        farmer_id=farmer.id,
        product_name=product.name,
        unit_label=product.unit_label,
        price_per_unit=price,
        quantity_units=quantity_units,
        total_amount=total,
        district=product.district,
        note=note or None,
        status=ShopOrderStatus.REQUESTED.value,
        idempotency_key=idempotency_key,
        fulfilment=method,
        # ``delivery_status`` is kept as the delivery axis it always was; it mirrors the
        # method so older reads (and the Phase-25 delivery history) stay meaningful.
        delivery_status=(
            DeliveryStatus.PENDING.value
            if method == FulfilmentMethod.DELIVERY.value
            else DeliveryStatus.NOT_REQUIRED.value
        ),
        payment_instruction=_payment_instruction(shop),
    )
    db.add(order)
    try:
        db.flush()
    except IntegrityError:
        # Two identical requests raced; the stored one wins.
        db.rollback()
        existing = order_for_key(db, farmer, idempotency_key)
        if existing is None:  # pragma: no cover - only reachable on a lost insert
            raise
        return existing, False
    return order, True


def _payment_instruction(shop: Shop) -> str | None:
    """Snapshot of what the shop published for payment, shown to both sides on the order."""
    if not shop.payment_mode:
        return None
    base = shop.payment_mode.replace("_", " ")
    return f"{base}: {shop.payment_reference}" if shop.payment_reference else base


def _lock_order(db: Session, order_id: int) -> ShopOrder:
    order = db.scalars(
        select(ShopOrder).where(ShopOrder.id == order_id).with_for_update()
    ).first()
    if order is None:
        raise _not_found("Order")
    return order


def _is_published_low(product: ShopProduct) -> bool:
    """The Phase-24 low-stock rule on the pool alone (no batches consulted).

    Used only where a pool-only edit just happened (:func:`update_product`), where batch
    units are unchanged and therefore cannot be what crossed the threshold.
    """
    return product.status == ProductStatus.PUBLISHED.value and is_low_stock(
        product.stock_units, product.low_stock_threshold
    )


def _sellable(db: Session, product: ShopProduct) -> int:
    return product.stock_units + stock.sellable_units_map(
        db, [product.id], stock_today()
    ).get(product.id, 0)


def _transition_blocked(method: str, status_value: str, action: OrderAction) -> str | None:
    """A 409 message when ``action`` is not allowed now, else ``None``.

    One table (``TRANSITIONS`` in :mod:`app.core.storefront`) decides every method/status
    pair, so a delivery order can never be "collected" and a pickup order can never be
    "delivered". Messages keep the Phase-25 wording where they overlap.
    """
    if is_allowed(method, status_value, action):
        return None
    allowed = actions_for(method, status_value)
    if not allowed:
        return f"This order is already {status_value} and cannot be {action.value}d"
    verbs = ", ".join(sorted(a.value for a in allowed))
    return (
        f"A {status_value} {method} order cannot be {action.value}ed; "
        f"allowed now: {verbs}"
    )


def confirm_order(db: Session, retailer: User, order_id: int) -> tuple[ShopOrder, bool]:
    """Confirm and **reserve** stock in the same transaction. Returns ``(order, reserved)``.

    A repeated confirmation is idempotent: it returns the order with ``reserved=False`` and
    must not reserve again. Allocation is batch-aware and first-expiry-first-out; every unit
    taken is recorded as an allocation row so cancellation restores exactly what was taken.
    The unit-taking steps are conditional updates, so competing confirmations for the last
    units cannot both succeed and stock cannot go negative.
    """
    order = _lock_order(db, order_id)
    if order.retailer_id != retailer.id:
        raise _not_found("Order")
    if order.status == ShopOrderStatus.CONFIRMED.value:
        # Already done — no second reservation.
        return order, False
    blocked = _transition_blocked(order.fulfilment, order.status, OrderAction.CONFIRM)
    if blocked:
        raise _order_conflict(blocked)

    product = db.get(ShopProduct, order.product_id, with_for_update=True)
    if product is None:  # pragma: no cover - FK guarantees it
        raise _not_found()
    if product.status != ProductStatus.PUBLISHED.value:
        raise _order_conflict(
            "This product is not published, so the order cannot be confirmed"
        )

    # The row is locked and this is its pre-reservation level: comparing it with the result of
    # allocation below is what tells a real above → at/below transition from a product that
    # was already low. Only a real transition alerts.
    was_low = product.status == ProductStatus.PUBLISHED.value and is_low_stock(
        _sellable(db, product), product.low_stock_threshold
    )

    allocations = stock.allocate(db, product, order.quantity_units, stock_today())
    for source, batch_id, units in allocations:
        db.add(
            ShopOrderAllocation(
                order_id=order.id, batch_id=batch_id, source=source, units=units
            )
        )

    order.status = ShopOrderStatus.CONFIRMED.value
    order.confirmed_at = datetime.now(UTC)
    db.flush()

    # The units were actually taken (a retry short-circuits above, so this runs once), and the
    # product has just crossed into low stock. Written in this same transaction.
    if not was_low:
        sellable_now = _sellable(db, product)
        if product.status == ProductStatus.PUBLISHED.value and is_low_stock(
            sellable_now, product.low_stock_threshold
        ):
            notifications.notify_low_stock(
                db,
                product,
                retailer_id=retailer.id,
                order_id=order.id,
                sellable_units=sellable_now,
            )
    return order, True


def decline_order(
    db: Session, retailer: User, order_id: int, *, reason: str | None = None
) -> ShopOrder:
    order = _lock_order(db, order_id)
    if order.retailer_id != retailer.id:
        raise _not_found("Order")
    blocked = _transition_blocked(order.fulfilment, order.status, OrderAction.DECLINE)
    if blocked:
        raise _order_conflict(blocked)
    order.status = ShopOrderStatus.DECLINED.value
    order.declined_at = datetime.now(UTC)
    order.declined_reason = reason or None
    db.flush()
    return order


def _allocations_of(db: Session, order_id: int) -> list[ShopOrderAllocation]:
    return list(
        db.scalars(
            select(ShopOrderAllocation).where(ShopOrderAllocation.order_id == order_id)
        ).all()
    )


def _release(db: Session, order: ShopOrder, allocations: list[ShopOrderAllocation]) -> None:
    """Give an order's units back exactly where they came from, once.

    Recorded by ``inventory_released_at``: a cancelled order cannot release twice even if two
    cancels raced (the order row is locked first, so they serialise).
    For pre-Retailer-Workspace orders confirmed without allocation rows (allocated before
    batches existed), the fallback returns the units to the product's pool — which is exactly
    where those orders took them from.
    """
    if order.inventory_released_at is not None:
        return
    if allocations:
        stock.restore(
            db, order.product_id, [(a.source, a.batch_id, a.units) for a in allocations]
        )
    else:
        stock.restore(db, order.product_id, [(stock.POOL, None, order.quantity_units)])
    order.inventory_released_at = datetime.now(UTC)
    db.flush()


def cancel_order(db: Session, user: User, order_id: int, *, side: str | None = None) -> ShopOrder:
    """Either party, before collection/delivery. A confirmed order releases its units once.

    ``side`` is the view the caller claimed. It records *which* party is cancelling and
    enforces that they are actually on that side of this order.
    """
    order = _lock_order(db, order_id)
    owner_side = _as_farmer_or_retailer(order, user)
    if side is not None and side != owner_side:
        # They hold the role, but not on this order — still a 404, like any other stranger.
        raise _not_found("Order")
    side = owner_side
    if order.status not in CANCELLABLE_STATUSES:
        raise _order_conflict(f"This order is already {order.status} and cannot be cancelled")
    blocked = _transition_blocked(order.fulfilment, order.status, OrderAction.CANCEL)
    if blocked:
        raise _order_conflict(blocked)

    was_holding = is_reserved(order.status)
    allocations = _allocations_of(db, order.id) if was_holding else []

    order.status = ShopOrderStatus.CANCELLED.value
    order.cancelled_at = datetime.now(UTC)
    order.cancelled_by = side
    if was_holding:
        _release(db, order, allocations)
    db.flush()
    db.refresh(order)
    return order


def collect_order(db: Session, retailer: User, order_id: int) -> ShopOrder:
    """The shop owner marks a confirmed pickup order collected; the farmer sees pickup done."""
    order = _lock_order(db, order_id)
    if order.retailer_id != retailer.id:
        raise _not_found("Order")
    blocked = _transition_blocked(order.fulfilment, order.status, OrderAction.COLLECT)
    if blocked:
        if order.status == ShopOrderStatus.CONFIRMED.value:
            raise _order_conflict(
                "This is a delivery order; mark it delivered instead of collected"
            )
        raise _order_conflict(blocked)
    order.status = ShopOrderStatus.COLLECTED.value
    order.collected_at = datetime.now(UTC)
    db.flush()
    return order


def deliver_order(db: Session, retailer: User, order_id: int) -> tuple[ShopOrder, bool]:
    """Mark a confirmed delivery order delivered, completing it. Returns ``(order, changed)``.

    For a delivery order this is the closing act: ``delivery_status`` goes ``pending`` →
    ``delivered`` and the order moves to ``collected`` — the existing "shop is done with it"
    status — so both methods end in the same terminal state, one by pickup and one by
    delivery. A repeat is idempotent; a pickup order cannot be delivered (409).

    Phase-25 rows whose ``delivery_status`` was set while ``fulfilment`` stayed ``pickup``
    are handled explicitly: the order reports ``pickup`` with ``pending`` delivery, and this
    action is allowed because the data says delivery was asked for.
    """
    order = _lock_order(db, order_id)
    if order.retailer_id != retailer.id:
        raise _not_found("Order")
    if order.delivery_status == DeliveryStatus.DELIVERED.value and order.status in (
        ShopOrderStatus.COLLECTED.value,
        ShopOrderStatus.CONFIRMED.value,
    ):
        return order, False  # idempotent
    if order.status == ShopOrderStatus.CANCELLED.value:
        raise _order_conflict("A cancelled order cannot be delivered")
    pending_delivery = order.delivery_status == DeliveryStatus.PENDING.value
    legacy_delivery = pending_delivery and order.fulfilment == FulfilmentMethod.PICKUP.value
    if not pending_delivery or (
        not legacy_delivery
        and not is_allowed(
            order.fulfilment, order.status, OrderAction.DELIVER
        )
    ):
        if order.fulfilment == FulfilmentMethod.PICKUP.value and not legacy_delivery:
            raise _order_conflict("This order is for shop pickup; it does not need delivery")
        raise _order_conflict(
            _transition_blocked(order.fulfilment, order.status, OrderAction.DELIVER)
            or "This order cannot be delivered"
        )
    order.delivery_status = DeliveryStatus.DELIVERED.value
    order.delivered_at = datetime.now(UTC)
    # Delivery completes a delivery order, the way collection completes a pickup order.
    order.status = ShopOrderStatus.COLLECTED.value
    order.collected_at = order.collected_at or datetime.now(UTC)
    db.flush()
    return order, True


def side_for(db: Session, user: User, view: str | None = None) -> str:
    """Which side of the shop-order table this account is browsing as.

    ``view`` is explicit when given, and it must be a role the account actually holds — a
    farmer-only account asking for the retailer view is a 403, not an empty list. When it is
    omitted the previous behaviour is the default: a retailer who owns a shop sees their
    shop's orders, and everyone else sees the orders they placed as a farmer.
    """
    holds_retailer = user.has_role(Role.RETAILER)
    if view is not None:
        if view == "retailer" and not holds_retailer:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                detail="The retailer view needs the retailer role",
            )
        if view == "farmer" and not user.has_role(Role.FARMER):
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                detail="The farmer view needs the farmer role",
            )
        return view
    if holds_retailer and shop_of(db, user) is not None:
        return "retailer"
    return "farmer"


def _order_query(side: str, user_id: int, status_filter: str | None):
    stmt = select(ShopOrder)
    if side == "farmer":
        stmt = stmt.where(ShopOrder.farmer_id == user_id)
    else:
        stmt = stmt.where(ShopOrder.retailer_id == user_id)
    if status_filter is not None:
        stmt = stmt.where(ShopOrder.status == status_filter)
    return stmt.order_by(ShopOrder.created_at.desc(), ShopOrder.id.desc())


def list_orders(
    db: Session,
    user: User,
    side: str,
    *,
    status_filter: str | None,
    limit: int,
    offset: int,
) -> tuple[list[ShopOrder], int]:
    stmt = _order_query(side, user.id, status_filter)
    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    items = list(db.scalars(stmt.limit(limit).offset(offset)).all())
    return items, total


def order_display(db: Session, orders: list[ShopOrder]) -> dict[int, dict]:
    """Shop and farmer names for a page of orders, in two queries."""
    if not orders:
        return {}
    shops = {
        s.id: s.name
        for s in db.scalars(select(Shop).where(Shop.id.in_({o.shop_id for o in orders}))).all()
    }
    farmers = {
        uid: name
        for uid, name in db.execute(
            select(User.id, User.name).where(User.id.in_({o.farmer_id for o in orders}))
        ).all()
    }
    return {
        o.id: {"shop_name": shops.get(o.shop_id), "farmer_name": farmers.get(o.farmer_id)}
        for o in orders
    }


# --- agreement corrections (owner) -----------------------------------------------


def revise_agreement(
    db: Session,
    retailer: User,
    order_id: int,
    *,
    quantity_units: int | None,
    price_per_unit: Decimal | None,
    reason: str | None,
) -> ShopOrder:
    """Correct the agreed quantity/price of one **open** order, keeping history.

    The rule the feature turns on: a correction is scoped to this order. The product's price
    and every other order keep their values, so a farmer's earlier purchase is never rewritten
    by a later edit. Only a ``requested`` order may be revised — once confirmed, the agreement
    is what stock was reserved against, so the only honest way to change it is cancel and
    re-order. The pre-correction agreement is appended to ``shop_order_price_revisions``.
    """
    order = _lock_order(db, order_id)
    if order.retailer_id != retailer.id:
        raise _not_found("Order")
    if order.status != ShopOrderStatus.REQUESTED.value:
        raise _order_conflict(
            "Only a requested order can be revised; cancel and re-order a confirmed one"
        )

    new_quantity = order.quantity_units if quantity_units is None else quantity_units
    new_price = (
        normalise_price(Decimal(order.price_per_unit))
        if price_per_unit is None
        else check_price(price_per_unit)
    )
    if new_quantity <= 0:
        raise _unprocessable("quantity must be greater than zero")
    if new_quantity > MAX_ORDER_UNITS:
        raise _unprocessable(f"quantity exceeds maximum of {MAX_ORDER_UNITS} units")
    if new_quantity == order.quantity_units and new_price == order.price_per_unit:
        return order

    # Stock was never reserved for a request; only the ask must still be satisfiable.
    product = db.get(ShopProduct, order.product_id)
    if product is None:  # pragma: no cover - FK guarantees it
        raise _not_found()
    if new_quantity > _sellable(db, product):
        raise _order_conflict(
            f"Only {_sellable(db, product)} {product.unit_label} in stock"
        )

    db.add(
        ShopOrderPriceRevision(
            order_id=order.id,
            revision=order.price_revision + 1,
            quantity_units=order.quantity_units,
            price_per_unit=order.price_per_unit,
            total_amount=order.total_amount,
            changed_by_id=retailer.id,
            reason=reason or None,
        )
    )
    order.quantity_units = new_quantity
    order.price_per_unit = new_price
    order.total_amount = normalise_price(new_price * new_quantity)
    order.price_revision += 1
    db.flush()
    return order


def revision_history(db: Session, order_id: int) -> list[ShopOrderPriceRevision]:
    return list(
        db.scalars(
            select(ShopOrderPriceRevision)
            .where(ShopOrderPriceRevision.order_id == order_id)
            .order_by(ShopOrderPriceRevision.revision.asc())
        ).all()
    )


def order_view(
    db: Session, order: ShopOrder, *, with_history: bool = False
) -> dict:
    """An order as the API shows it: stored fields plus derived next-actions.

    ``allowed_actions`` is the transition table applied to this order, so both sides render
    exactly the buttons the server will accept. ``history`` is only loaded for one order at a
    time (a page of orders does not need every revision).
    """
    from app.schemas.shop import ShopOrderRead

    data = ShopOrderRead.model_validate(order).model_dump()
    data["allowed_actions"] = sorted(
        actions_for(order.fulfilment, order.status), key=lambda a: a.value
    )
    data["fully_delivered"] = order.delivery_status == DeliveryStatus.DELIVERED.value
    if with_history:
        data["history"] = [
            {
                "revision": r.revision,
                "quantity_units": r.quantity_units,
                "price_per_unit": r.price_per_unit,
                "total_amount": r.total_amount,
                "reason": r.reason,
                "created_at": r.created_at,
            }
            for r in revision_history(db, order.id)
        ]
    return data
