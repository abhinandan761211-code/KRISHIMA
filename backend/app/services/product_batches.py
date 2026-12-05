"""Batch endpoints' service layer: receive, list and read lots of a product.

Ownership is the product's ownership — a batch belongs to whoever owns its product, and a
stranger's product is a 404 exactly as everywhere else in the shop module.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.shop import MAX_PRICE_PER_UNIT
from app.core.storefront import MAX_BATCH_UNITS, today as stock_today
from app.models.shop import ShopProduct, ShopProductBatch
from app.models.user import User
from app.services import batches as inventory
from app.services.shop import owned_product


def _conflict(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, detail=detail)


def _unprocessable(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=detail)


def check_batch_units(units: int) -> int:
    if not isinstance(units, int) or isinstance(units, bool):
        raise _unprocessable("units are counted in whole selling units")
    if units <= 0:
        raise _unprocessable("units must be greater than zero")
    if units > MAX_BATCH_UNITS:
        raise _unprocessable(f"units exceed the maximum of {MAX_BATCH_UNITS}")
    return units


def check_cost(cost: Decimal | None) -> Decimal | None:
    if cost is None:
        return None
    if cost <= 0 or cost > MAX_PRICE_PER_UNIT:
        raise _unprocessable(
            f"cost_per_unit must be greater than zero and at most {MAX_PRICE_PER_UNIT}"
        )
    return cost


def receive_batch(
    db: Session,
    owner: User,
    product_id: int,
    *,
    batch_number: str,
    units: int,
    manufactured_on: date | None,
    expiry_date: date | None,
    cost_per_unit: Decimal | None,
    note: str | None,
) -> ShopProductBatch:
    """Add a batch of sellable stock to a product.

    Because the units live on the batch, not in ``stock_units``, a stale product form that
    re-submits the old pool value cannot erase this receipt. A receipt may bring a product
    back *above* its low-stock threshold — a restock, which does not alert — or leave it low;
    a receipt never falls, so it never alerts on its own.

    An expiry in the past is accepted: a shop does buy old stock (and must be told it cannot
    be sold). The batch simply contributes nothing to sellable stock.
    """
    product = owned_product(db, owner, product_id)
    checked = check_batch_units(units)
    if (
        expiry_date is not None
        and manufactured_on is not None
        and expiry_date < manufactured_on
    ):
        raise _unprocessable("expiry_date cannot be before manufactured_on")

    batch = ShopProductBatch(
        product_id=product.id,
        shop_id=product.shop_id,
        batch_number=batch_number.strip(),
        manufactured_on=manufactured_on,
        expiry_date=expiry_date,
        received_units=checked,
        units=checked,
        cost_per_unit=check_cost(cost_per_unit),
        note=note or None,
    )
    # Check first so the common duplicate is a clean 409 without poisoning the transaction;
    # the unique constraint below is still the last word if two receipts race.
    duplicate = db.scalar(
        select(ShopProductBatch.id).where(
            ShopProductBatch.product_id == product.id,
            ShopProductBatch.batch_number == batch_number.strip(),
        )
    )
    if duplicate is not None:
        raise _conflict(f"Batch {batch_number!r} already exists for this product")

    db.add(batch)
    try:
        db.flush()
    except IntegrityError:
        raise _conflict(f"Batch {batch_number!r} already exists for this product") from None
    return batch


def list_batches(
    db: Session,
    owner: User,
    product_id: int,
    *,
    include_expired: bool,
    limit: int,
    offset: int,
) -> tuple[list[ShopProductBatch], int]:
    """Every lot of the product, depleted ones included — they are its stock history."""
    product = owned_product(db, owner, product_id)
    current = stock_today()
    stmt = select(ShopProductBatch).where(ShopProductBatch.product_id == product.id)
    if not include_expired:
        # A batch on its expiry date is still sellable today; only earlier dates are out.
        stmt = stmt.where(
            (ShopProductBatch.expiry_date.is_(None))
            | (ShopProductBatch.expiry_date >= current)
        )
    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    items = list(
        db.scalars(
            stmt.order_by(
                ShopProductBatch.expiry_date.asc().nulls_last(),
                ShopProductBatch.received_on.asc(),
                ShopProductBatch.id.asc(),
            )
            .limit(limit)
            .offset(offset)
        ).all()
    )
    return items, total


def product_with_batches(
    db: Session, owner: User, product_id: int
) -> tuple[ShopProduct, list[ShopProductBatch]]:
    product = owned_product(db, owner, product_id)
    return product, inventory.batches_of(db, product.id)


def expiring_batches(
    db: Session, shop_id: int, *, window_days: int
) -> list[tuple[ShopProductBatch, ShopProduct, int]]:
    """Batches that are expired or expire within ``window_days``, soonest first."""
    current = stock_today()
    horizon = current.fromordinal(current.toordinal() + window_days)
    rows = db.execute(
        select(ShopProductBatch, ShopProduct)
        .join(ShopProduct, ShopProduct.id == ShopProductBatch.product_id)
        .where(
            ShopProductBatch.shop_id == shop_id,
            ShopProductBatch.units > 0,
            ShopProductBatch.expiry_date.is_not(None),
            ShopProductBatch.expiry_date <= horizon,
        )
        .order_by(ShopProductBatch.expiry_date.asc(), ShopProductBatch.id.asc())
    ).all()
    return [
        (batch, product, (batch.expiry_date - current).days)
        for batch, product in rows
        if batch.expiry_date is not None
    ]


__all__ = [
    "check_batch_units",
    "expiring_batches",
    "list_batches",
    "product_with_batches",
    "receive_batch",
]
