"""Saved suppliers: saving, removing and listing farmers a buyer/retailer follows.

Rules:

* **One row per pair.** The unique constraint is the guarantee; a repeat save returns the
  existing row instead of failing, and a repeat removal is a no-op.
* **Only a farmer can be a supplier.** The target must hold the ``farmer`` role, checked
  from their real roles, so a buyer cannot "save" a transporter or itself.
* **Each account sees only its own rows**, scoped by ``owner_id``.
* **Name and active-listing count are derived**, using the marketplace's own
  ``CropListing.status == 'active'`` rule, so the count is never stale.
"""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.roles import Role
from app.models.crop_listing import CropListing
from app.models.supplier import SavedSupplier
from app.models.user import User

# The same visibility rule the marketplace browse uses.
ACTIVE = "active"


def _not_found(what: str = "Farmer") -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, detail=f"{what} not found")


def _unprocessable(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=detail)


def farmer_or_error(db: Session, supplier_id: int) -> User:
    """The farmer being saved.

    A missing account is 404. An account that is not a farmer is 422 — the request is
    well-formed but the target is not a valid supplier.
    """
    user = db.get(User, supplier_id)
    if user is None:
        raise _not_found()
    if not user.has_role(Role.FARMER):
        raise _unprocessable("Only a farmer account can be saved as a supplier")
    return user


def saved_supplier(db: Session, owner_id: int, supplier_id: int) -> SavedSupplier | None:
    return db.scalars(
        select(SavedSupplier).where(
            SavedSupplier.owner_id == owner_id, SavedSupplier.supplier_id == supplier_id
        )
    ).first()


def save_supplier(
    db: Session, owner: User, *, supplier_id: int
) -> tuple[SavedSupplier, bool]:
    """Save a farmer. Returns ``(row, created)``; a repeat save returns the existing row."""
    if supplier_id == owner.id:
        raise _unprocessable("You cannot save yourself as a supplier")

    farmer = farmer_or_error(db, supplier_id)

    row = SavedSupplier(owner_id=owner.id, supplier_id=farmer.id)
    savepoint = db.begin_nested()
    db.add(row)
    try:
        savepoint.commit()
    except IntegrityError:
        # One row per pair (uq_saved_suppliers_owner_supplier). A repeat save — or a
        # concurrent one — lands here; return the row that already exists.
        savepoint.rollback()
        existing = saved_supplier(db, owner.id, farmer.id)
        if existing is None:  # pragma: no cover - only reachable on a lost insert
            raise
        return existing, False
    return row, True


def remove_supplier(db: Session, owner: User, *, supplier_id: int) -> bool:
    """Remove a saved farmer. Returns whether anything was removed."""
    row = saved_supplier(db, owner.id, supplier_id)
    if row is None:
        # Idempotent: removing something not saved is not an error.
        return False
    db.delete(row)
    db.flush()
    return True


# --- listing ----------------------------------------------------------------


@dataclass(frozen=True)
class SupplierRow:
    farmer_id: int
    farmer_name: str
    active_listing_count: int
    saved_at: object


def active_listing_count(db: Session, farmer_id: int) -> int:
    return int(
        db.scalar(
            select(func.count())
            .select_from(CropListing)
            .where(
                CropListing.farmer_id == farmer_id,
                CropListing.status == ACTIVE,
            )
        )
        or 0
    )


def list_suppliers(db: Session, owner: User) -> list[SupplierRow]:
    """This account's saved farmers, newest first, with live listing counts.

    One query for the rows and their farmers, one grouped count for the listings — no
    N+1.
    """
    rows = db.execute(
        select(SavedSupplier, User)
        .join(User, User.id == SavedSupplier.supplier_id)
        .where(SavedSupplier.owner_id == owner.id)
        .order_by(SavedSupplier.created_at.desc(), SavedSupplier.id.desc())
    ).all()
    if not rows:
        return []

    farmer_ids = {farmer.id for _saved, farmer in rows}
    counts = dict(
        db.execute(
            select(CropListing.farmer_id, func.count())
            .where(
                CropListing.farmer_id.in_(farmer_ids),
                CropListing.status == ACTIVE,
            )
            .group_by(CropListing.farmer_id)
        ).all()
    )
    return [
        SupplierRow(
            farmer_id=farmer.id,
            farmer_name=farmer.name,
            active_listing_count=int(counts.get(farmer.id, 0)),
            saved_at=saved.created_at,
        )
        for saved, farmer in rows
    ]
