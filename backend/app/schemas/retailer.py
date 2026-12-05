"""Retailer Workspace: dashboard, sales reports, customers and recorded payments.

Money serialises as a decimal string (``"900.00"``) like every other amount in the API. The
report shapes deliberately keep **order value** and **recorded payments** in separate fields
with separate date rules; see :mod:`app.services.reports` for exactly what counts where.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer

from app.core.storefront import PaymentMode

Money = Annotated[
    Decimal,
    PlainSerializer(lambda v: format(v, "f"), return_type=str),
    Field(examples=["900.00"], description="INR"),
]


# --- dashboard -------------------------------------------------------------------


class DashboardCounts(BaseModel):
    """The headline numbers for the owner's home screen."""

    # Orders the shop must act on now (method-aware; see ``ACTIONABLE_STATUSES``).
    awaiting_action: int
    requested: int
    confirmed: int
    # Today, by order count and by value of sales confirmed today.
    today_orders: int
    today_order_value: Money
    today_payments: Money
    # Stock.
    products_total: int
    products_published: int
    low_stock_count: int
    out_of_stock_count: int
    expiring_soon_count: int
    expired_units: int
    sellable_units: int


class DashboardOrder(BaseModel):
    """A short order row on the dashboard."""

    id: int
    farmer_name: str | None
    product_name: str
    quantity_units: int
    unit_label: str
    total_amount: Money
    status: str
    fulfilment: str
    delivery_status: str
    created_at: datetime


class DashboardProduct(BaseModel):
    id: int
    name: str
    category: str
    unit_label: str
    sellable_units: int
    low_stock_threshold: int | None
    batch_count: int
    expired_units: int
    next_expiry_date: date | None


class DashboardExpiring(BaseModel):
    batch_id: int
    product_id: int
    product_name: str
    unit_label: str
    batch_number: str
    expiry_date: date
    units: int
    expired: bool
    days_left: int


class DashboardRead(BaseModel):
    shop_id: int
    as_of: date
    counts: DashboardCounts
    # The most useful work in each list, newest first.
    awaiting_action: list[DashboardOrder]
    low_stock: list[DashboardProduct]
    expiring: list[DashboardExpiring]


# --- sales report ----------------------------------------------------------------


class SalesBucket(BaseModel):
    """One day, month or year of sales.

    ``order_value`` and ``payments_received`` answer two different questions and are never
    added: value counts *confirmed* sales by the date they were confirmed; payments count money
    *received* by the date it arrived. Both are date-bounded by the half-open interval
    ``[start, end)`` of the bucket.
    """

    key: str = Field(description="2026-12-04 (day), 2026-12 (month) or 2026 (year)")
    label: str
    start: date
    end: date
    orders: int = Field(description="Distinct sales orders in the bucket")
    units: int = Field(description="Selling units in those orders")
    order_value: Money = Field(description="Sum of their agreed totals")
    payments_received: Money = Field(description="Recorded payments received in the bucket")


class SalesReport(BaseModel):
    """A dated range and its totals, bucketed by day, month or year.

    * ``order_value`` — totals of orders that are a **sale** (``confirmed``/``collected`` for
      pickup; ``confirmed`` for delivery) **and** whose ``confirmed_at`` falls in the range.
    * ``payments_received`` — recorded payments whose ``received_at`` falls in the range,
      regardless of the order's status.
    * ``excluded`` — what was left out of order value and why, so the numbers add up:
      requests not yet accepted, declined/cancelled orders, and sales confirmed outside the
      range even if the order was placed inside it.
    """

    shop_id: int
    granularity: str
    start: date
    end: date
    order_value: Money
    payments_received: Money
    orders: int
    units: int
    average_order_value: Money
    # Order counts that do not contribute to ``order_value``.
    requested_orders: int
    cancelled_orders: int
    declined_orders: int
    # Sales whose order was *placed* in range but *confirmed* outside it.
    sales_confirmed_outside_range: int
    buckets: list[SalesBucket]


# --- customers -------------------------------------------------------------------


class CustomerSummary(BaseModel):
    farmer_id: int
    name: str
    last_order_at: datetime
    first_order_at: datetime
    sales_orders: int = Field(description="Orders from this customer that count as sales")
    total_value: Money
    units: int
    payments_recorded: Money
    outstanding: Money = Field(
        description="Sale value minus recorded payments (never below zero)"
    )


class CustomerPage(BaseModel):
    items: list[CustomerSummary]
    total: int
    limit: int
    offset: int


class CustomerOrder(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    farmer_id: int
    product_name: str
    unit_label: str
    quantity_units: int
    price_per_unit: Money
    total_amount: Money
    status: str
    fulfilment: str
    created_at: datetime


class CustomerHistory(BaseModel):
    farmer_id: int
    name: str
    summary: CustomerSummary
    orders: list[CustomerOrder]
    page: int
    limit: int


# --- recorded payments -------------------------------------------------------------


class RecordedPayment(BaseModel):
    """A receipt the shop recorded against one order."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    order_id: int
    amount: Money
    method: str
    reference: str | None
    received_at: datetime
    note: str | None


class OrderPayments(BaseModel):
    order_id: int
    order_total: Money
    payments: list[RecordedPayment]
    received: Money
    outstanding: Money


class PaymentMethodTotal(BaseModel):
    method: PaymentMode
    amount: Money
    count: int


__all__ = [
    "CustomerHistory",
    "CustomerOrder",
    "CustomerPage",
    "CustomerSummary",
    "DashboardCounts",
    "DashboardExpiring",
    "DashboardOrder",
    "DashboardProduct",
    "DashboardRead",
    "Money",
    "OrderPayments",
    "PaymentMethodTotal",
    "RecordedPayment",
    "SalesBucket",
    "SalesReport",
]
