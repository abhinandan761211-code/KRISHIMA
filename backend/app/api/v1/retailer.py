"""Retailer Workspace: dashboard, sales reports, customers and recorded payments.

Everything here is the **owner's** view of one shop and is scoped to the shop the account
owns — a retailer with no shop gets 404, and no id from another shop is ever readable.
Reports and payments are separate endpoints because they answer separate questions; see
:mod:`app.services.reports` for the exact date rules.

| `GET`  | `/api/v1/retailer/dashboard`              | today's numbers, actionable orders, low stock, expiring batches |
| `GET`  | `/api/v1/retailer/reports/sales`           | order value + recorded payments, day/month/year buckets |
| `GET`  | `/api/v1/retailer/customers`               | customers of this shop, with totals |
| `GET`  | `/api/v1/retailer/customers/{farmer_id}`   | one customer's purchase history at this shop |
| `GET`  | `/api/v1/retailer/orders/{order_id}/payments` | payments recorded against one order |
| `POST` | `/api/v1/retailer/orders/{order_id}/payments` | record a receipt (not a settlement) |
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_db, require_roles
from app.core.roles import Role
from app.core.storefront import today as stock_today
from app.models.user import User
from app.schemas.retailer import (
    CustomerHistory,
    CustomerOrder,
    CustomerPage,
    CustomerSummary,
    DashboardRead,
    OrderPayments,
    RecordedPayment,
    SalesReport,
)
from app.schemas.shop import PaymentRecordCreate
from app.services import reports
from app.services import shop as shop_service

router = APIRouter(prefix="/retailer", tags=["retailer"])

DbSession = Annotated[Session, Depends(get_db)]
RetailerUser = Annotated[User, Depends(require_roles(Role.RETAILER))]


def _customer_summary(row: dict) -> CustomerSummary:
    return CustomerSummary.model_validate(row)


@router.get(
    "/dashboard",
    response_model=DashboardRead,
    summary="Actionable orders, stock and low-stock counts, today's totals (retailer)",
    responses={403: {"description": "Account lacks the retailer role"}, 404: {"description": "You have no shop yet"}},
)
def dashboard(
    owner: RetailerUser,
    db: DbSession,
    window_days: Annotated[
        int, Query(ge=0, le=365, description="How far ahead to list expiring batches")
    ] = 30,
    limit: Annotated[int, Query(ge=1, le=50)] = 10,
) -> DashboardRead:
    shop = shop_service.my_shop_or_404(db, owner)
    data = reports.dashboard(db, shop, window_days=window_days, list_size=limit)
    return DashboardRead.model_validate(data)


@router.get(
    "/reports/sales",
    response_model=SalesReport,
    summary="Order value and recorded payments, bucketed by day/month/year (retailer)",
    responses={
        403: {"description": "Account lacks the retailer role"},
        404: {"description": "You have no shop yet"},
        422: {"description": "Bad range or granularity"},
    },
)
def sales_report(
    owner: RetailerUser,
    db: DbSession,
    granularity: Annotated[
        Literal["day", "month", "year"],
        Query(description="Bucket size; defaults to day"),
    ] = "day",
    start: Annotated[
        date | None, Query(description="First day (inclusive); defaults to 30 days ago")
    ] = None,
    end: Annotated[
        date | None, Query(description="Day after the last day (exclusive); defaults to tomorrow")
    ] = None,
    period: Annotated[
        Literal["today", "this_month", "this_year"],
        Query(description="Shortcut for a single current period; overrides start/end"),
    ] = "this_month",
    offset: Annotated[
        int,
        Query(
            ge=-60,
            le=60,
            description="Shift the shortcut period back (negative) or forward (positive)",
        ),
    ] = 0,
) -> SalesReport:
    """Sales value counts *confirmed* sales by the date confirmed; payments count money
    *received* by the date it arrived. The two are reported separately and never summed.

    Without explicit ``start``/``end``, the window is the current day, month or year (per
    ``period``), shifted by ``offset`` periods — ``period=month&offset=-1`` is last month.
    """
    shop = shop_service.my_shop_or_404(db, owner)
    today = stock_today()
    if start is None and end is None:
        start, end = _shortcut_window(today, period, offset)
    elif start is None or end is None:
        start = start or today
        end = end or today + timedelta(days=1)
    data = reports.sales_report(db, shop, start=start, end=end, granularity=granularity)
    return SalesReport.model_validate(data)


def _shortcut_window(today: date, period: str, offset: int) -> tuple[date, date]:
    if period == "today":
        start = today + timedelta(days=offset)
        return start, start + timedelta(days=1)
    if period == "this_year":
        year = today.year + offset
        return date(year, 1, 1), date(year + 1, 1, 1)
    # this_month
    month_index = today.year * 12 + (today.month - 1) + offset
    year, month = divmod(month_index, 12)
    start = date(year, month + 1, 1)
    end = date(year + 1, 1, 1) if month == 11 else date(year, month + 2, 1)
    return start, end


@router.get(
    "/customers",
    response_model=CustomerPage,
    summary="Customers who have ordered from your shop, with totals (retailer)",
    responses={403: {"description": "Account lacks the retailer role"}, 404: {"description": "You have no shop yet"}},
)
def customers(
    owner: RetailerUser,
    db: DbSession,
    search: Annotated[str | None, Query(max_length=80, description="Match the customer's name")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> CustomerPage:
    shop = shop_service.my_shop_or_404(db, owner)
    rows, total = reports.customers(db, shop, search=search, limit=limit, offset=offset)
    return CustomerPage(
        items=[_customer_summary(r) for r in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/customers/{farmer_id}",
    response_model=CustomerHistory,
    summary="One customer's purchase history at your shop (retailer)",
    responses={
        403: {"description": "Account lacks the retailer role"},
        404: {"description": "You have no shop yet, or that customer never ordered from it"},
    },
)
def customer_history(
    farmer_id: int,
    owner: RetailerUser,
    db: DbSession,
    include_requests: Annotated[
        bool, Query(description="Also show requests and cancellations, not only sales")
    ] = False,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> CustomerHistory:
    shop = shop_service.my_shop_or_404(db, owner)
    data = reports.customer_history(
        db,
        shop,
        farmer_id,
        include_requests=include_requests,
        limit=limit,
        offset=offset,
    )
    if data is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Customer not found")
    return CustomerHistory(
        farmer_id=data["farmer_id"],
        name=data["name"],
        summary=_customer_summary(data["summary"]),
        orders=[CustomerOrder.model_validate(o) for o in data["orders"]],
        page=data["page"],
        limit=data["limit"],
    )


@router.get(
    "/orders/{order_id}/payments",
    response_model=OrderPayments,
    summary="Payments recorded against one of your orders (retailer)",
    responses={403: {"description": "Account lacks the retailer role"}, 404: {"description": "Order not found on your shop"}},
)
def order_payments(order_id: int, owner: RetailerUser, db: DbSession) -> OrderPayments:
    shop = shop_service.my_shop_or_404(db, owner)
    data = reports.order_payments(db, shop, order_id)
    return OrderPayments(
        order_id=data["order_id"],
        order_total=data["order_total"],
        payments=[RecordedPayment.model_validate(p) for p in data["payments"]],
        received=data["received"],
        outstanding=data["outstanding"],
    )


@router.post(
    "/orders/{order_id}/payments",
    response_model=RecordedPayment,
    status_code=status.HTTP_201_CREATED,
    summary="Record a payment received for one of your orders (retailer)",
    responses={
        403: {"description": "Account lacks the retailer role"},
        404: {"description": "Order not found on your shop"},
        409: {"description": "The order is not confirmed, so it cannot take a payment"},
        422: {"description": "Invalid amount or method"},
    },
)
def record_payment(
    order_id: int, payload: PaymentRecordCreate, owner: RetailerUser, db: DbSession
) -> RecordedPayment:
    """Bookkeeping only: the platform moves no money. Partial payments are allowed, and the
    amount is reported separately from the order's value."""
    shop = shop_service.my_shop_or_404(db, owner)
    payment = reports.record_payment(
        db,
        owner,
        shop,
        order_id,
        amount=payload.amount,
        method=payload.method,
        reference=payload.reference,
        received_at=payload.received_at,
        note=payload.note,
    )
    db.commit()
    db.refresh(payment)
    return RecordedPayment.model_validate(payment)
