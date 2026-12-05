"""Farm finance services (Phase 17).

Ownership reuses :func:`app.services.farms.get_farm`, the single definition of "this
farmer's farm" (another farmer's farm is a **404**, never 403). Totals are computed here,
in SQL, so the client never adds money and a page of entries can never disagree with the
totals shown above it.

Dates default to the **current month in India time** — a farmer's books are kept against
their own calendar day, not the server's UTC one.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.activity import IST, india_today
from app.core.finance import (
    CATEGORY_LABELS,
    EntryKind,
    net_cash_flow,
    normalise_amount,
    validate_category,
)
from app.core.payments import PaymentStatus
from app.models.farm import CropCycle, Farm
from app.models.finance import FarmFinanceEntry
from app.models.crop_listing import CropListing
from app.models.harvest import HarvestLot
from app.models.order import Order
from app.models.payment import OrderPayment
from app.models.user import User
from app.services.farms import get_farm, list_farms

ZERO = Decimal("0.00")


def _not_found() -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, detail="Finance entry not found")


def _unprocessable(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=detail)


# --- date ranges ------------------------------------------------------------


def month_bounds(day: date) -> tuple[date, date]:
    """First and last day of the month containing ``day`` (both inclusive)."""
    first = day.replace(day=1)
    # Last day = first day of next month minus one day; avoids month-length tables.
    next_month = (first.replace(day=28) + timedelta(days=4)).replace(day=1)
    return first, next_month - timedelta(days=1)


def resolve_range(
    start_date: date | None, end_date: date | None, *, today: date | None = None
) -> tuple[date, date]:
    """Apply the documented defaults: the current India month when a bound is missing."""
    day = today or india_today()
    first, last = month_bounds(day)
    start = start_date or first
    end = end_date or last
    if end < start:
        raise _unprocessable("end_date cannot be before start_date")
    return start, end


# --- totals -----------------------------------------------------------------


def _sum_for(db: Session, conditions: list) -> tuple[Decimal, Decimal, int]:
    """(income, expense, entry_count) for the given conditions, in one query."""
    rows = db.execute(
        select(
            FarmFinanceEntry.kind,
            func.coalesce(func.sum(FarmFinanceEntry.amount), 0),
            func.count(),
        )
        .where(*conditions)
        .group_by(FarmFinanceEntry.kind)
    ).all()
    income = ZERO
    expense = ZERO
    count = 0
    for kind, total, n in rows:
        count += int(n)
        amount = Decimal(total or 0)
        if kind == EntryKind.INCOME.value:
            income = amount
        elif kind == EntryKind.EXPENSE.value:
            expense = amount
    return income.quantize(Decimal("0.01")), expense.quantize(Decimal("0.01")), count


def totals_for(db: Session, farmer: User, *, start: date, end: date, farm_id: int | None) -> dict:
    conditions = [
        FarmFinanceEntry.farmer_id == farmer.id,
        FarmFinanceEntry.entry_date >= start,
        FarmFinanceEntry.entry_date <= end,
    ]
    if farm_id is not None:
        conditions.append(FarmFinanceEntry.farm_id == farm_id)
    income, expense, count = _sum_for(db, conditions)
    return {
        "income": income,
        "expense": expense,
        "net": net_cash_flow(income=income, expense=expense),
        "entry_count": count,
    }


# --- reads ------------------------------------------------------------------


def list_entries(
    db: Session, farmer: User, *, start: date, end: date, farm_id: int | None = None
) -> list[FarmFinanceEntry]:
    conditions = [
        FarmFinanceEntry.farmer_id == farmer.id,
        FarmFinanceEntry.entry_date >= start,
        FarmFinanceEntry.entry_date <= end,
    ]
    if farm_id is not None:
        conditions.append(FarmFinanceEntry.farm_id == farm_id)
    return list(
        db.scalars(
            select(FarmFinanceEntry)
            .where(*conditions)
            .order_by(FarmFinanceEntry.entry_date.desc(), FarmFinanceEntry.id.desc())
        ).all()
    )


def farm_names(db: Session, farmer: User) -> dict[int, str]:
    return {f.id: f.name for f in list_farms(db, farmer)}


def get_entry(db: Session, entry_id: int, farmer: User) -> FarmFinanceEntry:
    entry = db.get(FarmFinanceEntry, entry_id)
    if entry is None or entry.farmer_id != farmer.id:
        raise _not_found()
    return entry


def overview(db: Session, farmer: User, *, start: date, end: date) -> dict:
    """One summary row per farm (including farms with no entries) plus the overall total."""
    conditions = [
        FarmFinanceEntry.farmer_id == farmer.id,
        FarmFinanceEntry.entry_date >= start,
        FarmFinanceEntry.entry_date <= end,
    ]
    rows = db.execute(
        select(
            FarmFinanceEntry.farm_id,
            FarmFinanceEntry.kind,
            func.coalesce(func.sum(FarmFinanceEntry.amount), 0),
            func.count(),
        )
        .where(*conditions)
        .group_by(FarmFinanceEntry.farm_id, FarmFinanceEntry.kind)
    ).all()

    by_farm: dict[int, dict[str, object]] = {}
    for farm_id, kind, total, n in rows:
        bucket = by_farm.setdefault(
            farm_id, {"income": ZERO, "expense": ZERO, "entry_count": 0}
        )
        bucket[kind] = Decimal(total or 0)
        bucket["entry_count"] = int(bucket["entry_count"]) + int(n)

    farms = []
    for farm in list_farms(db, farmer):
        bucket = by_farm.get(farm.id, {"income": ZERO, "expense": ZERO, "entry_count": 0})
        income = Decimal(bucket["income"]).quantize(Decimal("0.01"))
        expense = Decimal(bucket["expense"]).quantize(Decimal("0.01"))
        farms.append(
            {
                "farm_id": farm.id,
                "farm_name": farm.name,
                "income": income,
                "expense": expense,
                "net": net_cash_flow(income=income, expense=expense),
                "entry_count": bucket["entry_count"],
            }
        )

    totals = totals_for(db, farmer, start=start, end=end, farm_id=None)
    return {"start_date": start, "end_date": end, "farms": farms, "totals": totals}


# --- writes -----------------------------------------------------------------


def _validated(kind: str, category: str, amount: object) -> tuple[str, str, Decimal]:
    try:
        validate_category(kind, category)
        value = normalise_amount(amount)
    except ValueError as exc:
        raise _unprocessable(str(exc)) from exc
    return kind, category, value


def create_entry(
    db: Session,
    farmer: User,
    *,
    farm_id: int,
    entry_date: date,
    kind: str,
    category: str,
    amount: object,
    note: str | None,
) -> FarmFinanceEntry:
    """Add an entry to one of the farmer's own farms (404 if not theirs)."""
    farm = get_farm(db, farm_id, farmer)
    kind, category, value = _validated(kind, category, amount)

    entry = FarmFinanceEntry(
        farm_id=farm.id,
        farmer_id=farmer.id,
        entry_date=entry_date,
        kind=kind,
        category=category,
        amount=value,
        note=note,
    )
    db.add(entry)
    db.flush()
    return entry


def update_entry(
    db: Session,
    farmer: User,
    entry: FarmFinanceEntry,
    *,
    entry_date: date | None,
    kind: str | None,
    category: str | None,
    amount: object | None,
    note: str | None,
    note_set: bool,
) -> FarmFinanceEntry:
    """Edit an entry. Kind and category are validated together after the change."""
    new_kind = kind if kind is not None else entry.kind
    new_category = category if category is not None else entry.category
    new_amount = amount if amount is not None else entry.amount
    new_kind, new_category, value = _validated(new_kind, new_category, new_amount)

    if entry_date is not None:
        entry.entry_date = entry_date
    entry.kind = new_kind
    entry.category = new_category
    entry.amount = value
    if note_set:
        entry.note = note
    db.flush()
    return entry


def delete_entry(db: Session, farmer: User, entry: FarmFinanceEntry) -> None:
    db.delete(entry)
    db.flush()


def label_for(category: str) -> str:
    return CATEGORY_LABELS.get(category, category.replace("_", " ").title())


# --- confirmed crop payments (read-only, Phase 18) -------------------------- #

NO_FARM_LABEL = "No farm linked"


def india_day_bounds(start: date, end: date) -> tuple[datetime, datetime]:
    """Half-open UTC instants covering ``[start, end]`` as **India calendar days**.

    A payment confirmed at 02:00 IST on 5 Dec is stored as 20:30 UTC on 4 Dec. Filtering on
    the raw UTC column would put it in the wrong day, so the range is expressed as
    00:00 IST on ``start`` up to (exclusive) 00:00 IST on the day after ``end``.
    """
    start_ist = datetime(start.year, start.month, start.day, tzinfo=IST)
    end_ist = datetime(end.year, end.month, end.day, tzinfo=IST) + timedelta(days=1)
    return start_ist.astimezone(UTC), end_ist.astimezone(UTC)


def confirmed_payments(
    db: Session, farmer: User, *, start: date, end: date, farm_id: int | None = None
) -> dict:
    """Crop orders whose payment **the farmer confirmed**, with a dedicated revenue total.

    * ``crop_amount`` is the order's locked produce total (``orders.total_amount``) — the
      agreed crop money. ``delivery_charge`` is shown separately and is **never** counted
      as crop revenue, so a ₹20,000 order with a ₹350 charge contributes ₹20,000.
    * A harvest-linked sale is attributed to the farm behind its harvest lot; every other
      sale (an unlinked listing, or a lot whose farm has gone) is ``No farm linked`` and is
      therefore excluded whenever a specific farm is chosen.
    * This total is **separate** from recorded cash flow: only orders the platform
      recorded are counted, so a farmer's manual "crop sale" entry cannot double-count
      the same sale.
    """
    lo, hi = india_day_bounds(start, end)
    payment = OrderPayment.status == PaymentStatus.PAID.value
    conditions = [
        Order.farmer_id == farmer.id,
        payment,
        OrderPayment.confirmed_at >= lo,
        OrderPayment.confirmed_at < hi,
    ]
    if farm_id is not None:
        conditions.append(HarvestLot.farmer_id == farmer.id)
        conditions.append(CropCycle.farm_id == farm_id)

    rows = db.execute(
        select(
            Order.id,
            Order.crop,
            Order.quantity_kg,
            Order.total_amount,
            OrderPayment.delivery_charge,
            OrderPayment.confirmed_at,
            OrderPayment.method,
            Farm.id.label("farm_id"),
            Farm.name.label("farm_name"),
        )
        .join(OrderPayment, OrderPayment.order_id == Order.id)
        .outerjoin(CropListing, CropListing.id == Order.listing_id)
        .outerjoin(HarvestLot, HarvestLot.id == CropListing.harvest_lot_id)
        # The farm lives on the lot's crop cycle, not on the lot itself.
        .outerjoin(CropCycle, CropCycle.id == HarvestLot.cycle_id)
        .outerjoin(Farm, Farm.id == CropCycle.farm_id)
        .where(*conditions)
        .order_by(OrderPayment.confirmed_at.desc(), Order.id.desc())
    ).all()

    items = []
    crop_revenue = ZERO
    delivery_total = ZERO
    for (order_id, crop, quantity_kg, total_amount, charge, confirmed_at, method,
         linked_farm_id, farm_name) in rows:
        crop_amount = Decimal(total_amount or 0).quantize(Decimal("0.01"))
        charge_amount = (
            Decimal(charge).quantize(Decimal("0.01")) if charge is not None else None
        )
        crop_revenue += crop_amount
        if charge_amount is not None:
            delivery_total += charge_amount
        items.append(
            {
                "order_id": order_id,
                "crop": crop,
                "quantity_kg": Decimal(quantity_kg or 0),
                "crop_amount": crop_amount,
                "delivery_charge": charge_amount,
                "confirmed_at": confirmed_at,
                "method": method,
                "farm_id": linked_farm_id,
                "farm_name": farm_name or NO_FARM_LABEL,
                "farm_linked": linked_farm_id is not None,
            }
        )

    return {
        "items": items,
        "confirmed_crop_revenue": crop_revenue.quantize(Decimal("0.01")),
        "confirmed_delivery_total": delivery_total.quantize(Decimal("0.01")),
        "entry_count": len(items),
    }


__all__ = [
    "NO_FARM_LABEL",
    "confirmed_payments",
    "create_entry",
    "delete_entry",
    "farm_names",
    "get_entry",
    "india_day_bounds",
    "label_for",
    "list_entries",
    "month_bounds",
    "overview",
    "resolve_range",
    "totals_for",
    "update_entry",
]
