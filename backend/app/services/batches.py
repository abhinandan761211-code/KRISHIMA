"""Batch inventory: sellable quantities and expiry-aware allocation.

The one rule everything else reads:

    **sellable units = the product's untracked pool (``stock_units``)
                       + units left in every batch whose expiry has not passed.**

A batch expires at the *end* of ``expiry_date``; on the next day its units are still physical
stock but are never sellable again (``expired_units``). The product's ``stock_units`` is the
pool: stock that predates batches, plus anything the owner tops up without naming a batch —
which is exactly how every product created before this feature keeps working.

Allocation order on confirmation is **first-expiry-first-out**:

1. batches with an expiry date, earliest first;
2. batches without an expiry date, oldest received first;
3. the untracked pool last — it is stock with no provenance, so dated lots leave first.

Every step is a conditional ``UPDATE ... WHERE units >= :take RETURNING units``. The row the
statement matches is locked for the rest of the transaction, so two confirmations competing for
the last units in one batch slip past each other — and after the row returns, no two give back
the same units either. Nothing here commits: callers do, in the same transaction as the order.
"""

from __future__ import annotations

from datetime import date

from fastapi import HTTPException, status
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.storefront import is_expired
from app.models.shop import ShopProduct, ShopProductBatch

POOL = "pool"
BATCH = "batch"


def _conflict(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, detail=detail)


# --- reads -----------------------------------------------------------------------


def sellable_units_map(db: Session, product_ids: list[int], today: date) -> dict[int, int]:
    """Non-expired batch units per product, for one page of products. Missing = 0."""
    if not product_ids:
        return {}
    rows = db.execute(
        select(ShopProductBatch.product_id, func.coalesce(func.sum(ShopProductBatch.units), 0))
        .where(
            ShopProductBatch.product_id.in_(product_ids),
            ShopProductBatch.units > 0,
            (ShopProductBatch.expiry_date.is_(None)) | (ShopProductBatch.expiry_date >= today),
        )
        .group_by(ShopProductBatch.product_id)
    ).all()
    return {product_id: int(total) for product_id, total in rows}


def expired_units_map(db: Session, product_ids: list[int], today: date) -> dict[int, int]:
    """Units stuck in expired batches per product, so the owner can see and write them off."""
    if not product_ids:
        return {}
    rows = db.execute(
        select(ShopProductBatch.product_id, func.coalesce(func.sum(ShopProductBatch.units), 0))
        .where(
            ShopProductBatch.product_id.in_(product_ids),
            ShopProductBatch.units > 0,
            ShopProductBatch.expiry_date.is_not(None),
            ShopProductBatch.expiry_date < today,
        )
        .group_by(ShopProductBatch.product_id)
    ).all()
    return {product_id: int(total) for product_id, total in rows}


def sellable_units_of_product(db: Session, product: ShopProduct, today: date) -> int:
    return product.stock_units + sellable_units_map(db, [product.id], today).get(product.id, 0)


def sellable_total(db: Session, shop_id: int, today: date) -> int:
    """Sellable units across a shop, in one query (dashboard stock count)."""
    pool = db.scalar(
        select(func.coalesce(func.sum(ShopProduct.stock_units), 0)).where(
            ShopProduct.shop_id == shop_id
        )
    ) or 0
    batches = db.scalar(
        select(func.coalesce(func.sum(ShopProductBatch.units), 0)).where(
            ShopProductBatch.shop_id == shop_id,
            ShopProductBatch.units > 0,
            (ShopProductBatch.expiry_date.is_(None))
            | (ShopProductBatch.expiry_date >= today),
        )
    ) or 0
    return int(pool) + int(batches)


def batches_of(db: Session, product_id: int) -> list[ShopProductBatch]:
    """All batches of a product, soonest expiry first (undated last), for display."""
    return list(
        db.scalars(
            select(ShopProductBatch)
            .where(ShopProductBatch.product_id == product_id)
            .order_by(
                ShopProductBatch.expiry_date.asc().nulls_last(),
                ShopProductBatch.received_on.asc(),
                ShopProductBatch.id.asc(),
            )
        ).all()
    )


def batch_view(batch: ShopProductBatch, today: date) -> dict:
    return {
        "id": batch.id,
        "product_id": batch.product_id,
        "batch_number": batch.batch_number,
        "manufactured_on": batch.manufactured_on,
        "expiry_date": batch.expiry_date,
        "received_on": batch.received_on,
        "received_units": batch.received_units,
        "units": batch.units,
        "cost_per_unit": batch.cost_per_unit,
        "note": batch.note,
        "expired": is_expired(batch.expiry_date, today),
        # Only a non-expired batch with units contributes to sellable stock.
        "sellable": batch.units if not is_expired(batch.expiry_date, today) else 0,
        "created_at": batch.created_at,
        "updated_at": batch.updated_at,
    }


# --- allocation --------------------------------------------------------------------


def allocate(
    db: Session, product: ShopProduct, units: int, today: date
) -> list[tuple[str, int | None, int]]:
    """Take ``units`` sellable units of ``product``; return ``[(source, batch_id, units)]``.

    Raises 409 when sellable stock cannot cover the request. On failure nothing of this
    order's partial allocation is kept: the caller rolls back (its transaction contains the
    whole confirmation), so a half-taken batch is never committed.
    """
    remaining = units
    allocations: list[tuple[str, int | None, int]] = []

    batches = db.scalars(
        select(ShopProductBatch)
        .where(
            ShopProductBatch.product_id == product.id,
            ShopProductBatch.units > 0,
            (ShopProductBatch.expiry_date.is_(None)) | (ShopProductBatch.expiry_date >= today),
        )
        # FIFO by expiry: dated lots first, earliest expiry first, undated lots last.
        .order_by(
            ShopProductBatch.expiry_date.asc().nulls_last(),
            ShopProductBatch.received_on.asc(),
            ShopProductBatch.id.asc(),
        )
        .with_for_update(skip_locked=False)
    ).all()

    for batch in batches:
        if remaining == 0:
            break
        take = min(batch.units, remaining)
        taken = db.execute(
            update(ShopProductBatch)
            .where(
                ShopProductBatch.id == batch.id,
                ShopProductBatch.units >= take,
                (ShopProductBatch.expiry_date.is_(None))
                | (ShopProductBatch.expiry_date >= today),
            )
            # ``take`` is subtracted *inside* the statement from the row's own value, so two
            # confirmations over the same batch each decrement what is actually there and the
            # row can never go negative (the CHECK on ``units >= 0`` would refuse it anyway).
            .values(units=ShopProductBatch.units - take)
            .returning(ShopProductBatch.units)
        ).first()
        if taken is None:
            # The batch emptied just before this statement matched. Nothing was taken from it,
            # so ``remaining`` is unchanged and the next batch (or the pool) covers the units.
            continue
        allocations.append((BATCH, batch.id, take))
        remaining -= take

    if remaining:
        pool_taken = remaining
        # The untracked pool is unreserved, untracked stock. The same guard as before keeps it
        # from going negative: the UPDATE matches no row when there is not enough.
        taken = db.execute(
            update(ShopProduct)
            .where(
                ShopProduct.id == product.id,
                ShopProduct.stock_units >= pool_taken,
            )
            .values(stock_units=ShopProduct.stock_units - pool_taken)
            .returning(ShopProduct.stock_units)
        ).first()
        if taken is None:
            # Do not read sellable stock through ``product``: it may still hold a value read
            # before a concurrent confirmation committed, which would mislead the message.
            db.expire(product, ["stock_units"])
            db.refresh(product)
            raise _conflict(
                f"Insufficient stock: {sellable_units_of_product(db, product, today)} "
                f"{product.unit_label} sellable, {units} requested"
            )
        allocations.append((POOL, None, pool_taken))

    return allocations


def restore(db: Session, product_id: int, allocations: list[tuple[str, int | None, int]]) -> None:
    """Give back exactly what :func:`allocate` took, to the same batch or to the pool."""
    for source, batch_id, units in allocations:
        if source == BATCH and batch_id is not None:
            db.execute(
                update(ShopProductBatch)
                .where(ShopProductBatch.id == batch_id)
                .values(units=ShopProductBatch.units + units)
            )
        else:
            db.execute(
                update(ShopProduct)
                .where(ShopProduct.id == product_id)
                .values(stock_units=ShopProduct.stock_units + units)
            )


__all__ = [
    "BATCH",
    "POOL",
    "allocate",
    "batch_view",
    "batches_of",
    "expired_units_map",
    "restore",
    "sellable_total",
    "sellable_units_map",
    "sellable_units_of_product",
]
