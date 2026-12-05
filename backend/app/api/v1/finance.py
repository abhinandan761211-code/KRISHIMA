"""Farm finance (Phase 17).

| Method | Path | Who |
| --- | --- | --- |
| `GET` | `/api/v1/finance` | farmer — entries + server totals (`?farm_id=`, `?start_date=`, `?end_date=`) |
| `GET` | `/api/v1/finance/overview` | farmer — per-farm summary for the range |
| `POST` | `/api/v1/farms/{id}/finance` | farmer — add an entry to **their own** farm |
| `PATCH` | `/api/v1/finance/{id}` | owning farmer — edit an entry |
| `DELETE` | `/api/v1/finance/{id}` | owning farmer — delete an entry |

Dates default to the **current month in India time**. Totals (`income`, `expense`, `net`)
are computed on the server in SQL, so the client never adds money. Ownership reuses
:func:`app.services.farms.get_farm`: another farmer's farm or entry is a 404, never 403.
"""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status

from app.api.deps import DbSession, require_roles
from app.core.finance import CATEGORIES_BY_KIND
from app.core.roles import Role
from app.models.finance import FarmFinanceEntry
from app.models.user import User
from app.schemas.finance import (
    ConfirmedPaymentRow,
    ConfirmedPaymentsPage,
    FinanceEntryRead,
    FinanceEntryWrite,
    FinanceOverview,
    FinancePage,
    FinanceTotals,
)
from app.services import finance as service
from app.services.farms import get_farm

router = APIRouter(tags=["finance"])

FarmerUser = Annotated[User, Depends(require_roles(Role.FARMER))]


def _to_read(entry: FarmFinanceEntry, names: dict[int, str]) -> FinanceEntryRead:
    data = FinanceEntryRead.model_validate(entry)
    data.farm_name = names.get(entry.farm_id)
    data.category_label = service.label_for(entry.category)
    return data


@router.get(
    "/finance/categories",
    summary="Income and expense categories (farmer)",
)
def categories(farmer: FarmerUser) -> dict[str, list[str]]:
    """The two vocabularies, so the UI never hard-codes them."""
    return {kind: list(values) for kind, values in CATEGORIES_BY_KIND.items()}


@router.get(
    "/finance",
    response_model=FinancePage,
    summary="Your farm finance entries with totals (farmer)",
    responses={
        403: {"description": "Account lacks the farmer role"},
        404: {"description": "The farm filter is not yours"},
        422: {"description": "end_date is before start_date"},
    },
)
def list_finance(
    farmer: FarmerUser,
    db: DbSession,
    farm_id: Annotated[int | None, Query(gt=0)] = None,
    start_date: Annotated[date | None, Query()] = None,
    end_date: Annotated[date | None, Query()] = None,
) -> FinancePage:
    if farm_id is not None:
        get_farm(db, farm_id, farmer)  # 404 if not yours
    start, end = service.resolve_range(start_date, end_date)
    entries = service.list_entries(db, farmer, start=start, end=end, farm_id=farm_id)
    names = service.farm_names(db, farmer)
    totals = service.totals_for(db, farmer, start=start, end=end, farm_id=farm_id)
    return FinancePage(
        items=[_to_read(e, names) for e in entries],
        totals=FinanceTotals(**totals),
        start_date=start,
        end_date=end,
        farm_id=farm_id,
    )


@router.get(
    "/finance/overview",
    response_model=FinanceOverview,
    summary="Per-farm income/expense/net for a range (farmer)",
    responses={422: {"description": "end_date is before start_date"}},
)
def finance_overview(
    farmer: FarmerUser,
    db: DbSession,
    start_date: Annotated[date | None, Query()] = None,
    end_date: Annotated[date | None, Query()] = None,
) -> FinanceOverview:
    start, end = service.resolve_range(start_date, end_date)
    return FinanceOverview(**service.overview(db, farmer, start=start, end=end))


@router.get(
    "/finance/confirmed-payments",
    response_model=ConfirmedPaymentsPage,
    summary="Confirmed crop payments, read-only, with a dedicated revenue total (farmer)",
    responses={
        403: {"description": "Account lacks the farmer role"},
        404: {"description": "The farm filter is not yours"},
        422: {"description": "end_date is before start_date"},
    },
)
def confirmed_payments(
    farmer: FarmerUser,
    db: DbSession,
    farm_id: Annotated[int | None, Query(gt=0)] = None,
    start_date: Annotated[date | None, Query()] = None,
    end_date: Annotated[date | None, Query()] = None,
) -> ConfirmedPaymentsPage:
    """Orders the farmer confirmed payment for, filtered by **confirmation date in India**.

    Read-only. ``crop_amount`` is the agreed crop money and excludes the delivery charge.
    A sale is attributed to the farm behind its harvest lot, or shown as *No farm linked*.
    The revenue total is reported separately from recorded cash flow so a manual entry
    cannot double-count the sale.
    """
    if farm_id is not None:
        get_farm(db, farm_id, farmer)  # 404 if not yours
    start, end = service.resolve_range(start_date, end_date)
    data = service.confirmed_payments(db, farmer, start=start, end=end, farm_id=farm_id)
    return ConfirmedPaymentsPage(
        items=[ConfirmedPaymentRow(**row) for row in data["items"]],
        confirmed_crop_revenue=data["confirmed_crop_revenue"],
        confirmed_delivery_total=data["confirmed_delivery_total"],
        entry_count=data["entry_count"],
        start_date=start,
        end_date=end,
        farm_id=farm_id,
    )


@router.post(
    "/farms/{farm_id}/finance",
    response_model=FinanceEntryRead,
    status_code=status.HTTP_201_CREATED,
    summary="Add an income or expense entry to your farm",
    responses={
        404: {"description": "Farm not found or not yours"},
        422: {"description": "Non-positive amount, too many decimals, or a category that does not match the kind"},
    },
)
def create_entry(
    farm_id: int, payload: FinanceEntryWrite, farmer: FarmerUser, db: DbSession
) -> FinanceEntryRead:
    entry = service.create_entry(
        db,
        farmer,
        farm_id=farm_id,
        entry_date=payload.entry_date,
        kind=payload.kind.value,
        category=payload.category,
        amount=payload.amount,
        note=payload.note,
    )
    db.commit()
    db.refresh(entry)
    return _to_read(entry, service.farm_names(db, farmer))


@router.patch(
    "/finance/{entry_id}",
    response_model=FinanceEntryRead,
    summary="Edit one of your finance entries",
    responses={
        404: {"description": "Entry not found or not yours"},
        422: {"description": "Invalid amount or category for the kind"},
    },
)
def update_entry(
    entry_id: int, payload: FinanceEntryWrite, farmer: FarmerUser, db: DbSession
) -> FinanceEntryRead:
    entry = service.get_entry(db, entry_id, farmer)
    service.update_entry(
        db,
        farmer,
        entry,
        entry_date=payload.entry_date,
        kind=payload.kind.value,
        category=payload.category,
        amount=payload.amount,
        note=payload.note,
        note_set=True,
    )
    db.commit()
    db.refresh(entry)
    return _to_read(entry, service.farm_names(db, farmer))


@router.delete(
    "/finance/{entry_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete one of your finance entries",
    responses={404: {"description": "Entry not found or not yours"}},
)
def delete_entry(entry_id: int, farmer: FarmerUser, db: DbSession) -> Response:
    entry = service.get_entry(db, entry_id, farmer)
    service.delete_entry(db, farmer, entry)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
