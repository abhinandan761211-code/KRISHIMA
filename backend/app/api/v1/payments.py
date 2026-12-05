"""Manual payment tracking for crop orders (Phase 10).

| Action | Who |
| --- | --- |
| read the payment state | owning farmer, buyer (others 404) |
| set the agreed delivery charge | owning farmer (buyer 403) |
| submit a payment reference | the buyer (farmer 403) |
| confirm the money arrived | owning farmer (buyer 403) |

Every mutation locks the order row first (the same lock order as cancel, pickup and
delivery), so a payment change cannot interleave with a cancellation. Repeated
submissions are safe: an exact retry returns ``200`` with the stored row, and only a
first submission returns ``201``.

Payment status never changes delivery status, and vice versa.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response, status

from app.api.deps import CurrentUser, DbSession, require_roles
from app.core.roles import Role
from app.models.order import Order
from app.models.user import User
from app.schemas.payment import (
    DeliveryChargeWrite,
    PaymentDetail,
    PaymentEventRead,
    PaymentRead,
    PaymentSubmit,
)
from app.services.payments import (
    confirm_payment,
    payment_events,
    payment_for,
    payment_summary,
    set_delivery_charge,
    submit_payment,
)
from app.services.orders import lock_order

router = APIRouter(tags=["payments"])

FarmerUser = Annotated[User, Depends(require_roles(Role.FARMER))]


def _order_or_404(db: DbSession, order_id: int) -> Order:
    order = db.get(Order, order_id)
    if order is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Order not found")
    return order


def _party_or_404(order: Order, user: User) -> None:
    if user.id not in (order.farmer_id, order.buyer_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Order not found")


def _read(db: DbSession, order: Order) -> PaymentRead:
    return PaymentRead(**payment_summary(order, payment_for(db, order.id)))


@router.get(
    "/orders/{order_id}/payment",
    response_model=PaymentDetail,
    summary="The payment state of an order (buyer or owning farmer)",
    responses={404: {"description": "Order not found or not visible to the caller"}},
)
def get_payment(order_id: int, current_user: CurrentUser, db: DbSession) -> PaymentDetail:
    order = _order_or_404(db, order_id)
    _party_or_404(order, current_user)
    summary = payment_summary(order, payment_for(db, order.id))
    events = payment_events(db, order.id)
    return PaymentDetail(
        **summary,
        events=[PaymentEventRead.model_validate(e) for e in events],
    )


@router.put(
    "/orders/{order_id}/payment/charge",
    response_model=PaymentRead,
    summary="Agree the delivery charge (owning farmer, before any payment is sent)",
    responses={
        403: {"description": "Account lacks the farmer role, or is not this order's farmer"},
        404: {"description": "Order not found or not on this farmer's listings"},
        409: {"description": "Order cancelled/not confirmed, or a payment was already sent"},
        422: {"description": "Charge negative or with more than 2 decimal places"},
    },
)
def put_delivery_charge(
    order_id: int,
    payload: DeliveryChargeWrite,
    farmer: FarmerUser,
    db: DbSession,
) -> PaymentRead:
    order = lock_order(db, order_id)
    row, _changed = set_delivery_charge(
        db, order, farmer, delivery_charge=payload.delivery_charge
    )
    db.commit()
    db.refresh(row)
    return _read(db, order)


@router.post(
    "/orders/{order_id}/payment",
    response_model=PaymentRead,
    summary="Submit a payment reference (buyer; idempotent on an exact retry)",
    responses={
        200: {"description": "This exact payment was already submitted; returned unchanged"},
        403: {"description": "Only the buyer of this order can submit a payment"},
        404: {"description": "Order not found or not the caller's order"},
        409: {"description": "Order not payable, or the farmer already confirmed payment"},
        422: {"description": "Unknown method or a reference that is too short"},
    },
)
def post_payment(
    order_id: int,
    payload: PaymentSubmit,
    current_user: CurrentUser,
    db: DbSession,
    response: Response,
) -> PaymentRead:
    order = lock_order(db, order_id)
    row, changed = submit_payment(
        db,
        order,
        current_user,
        method=payload.method,
        reference=payload.reference,
        expected_total=payload.expected_total,
    )
    db.commit()
    db.refresh(row)
    response.status_code = status.HTTP_201_CREATED if changed else status.HTTP_200_OK
    return _read(db, order)


@router.post(
    "/orders/{order_id}/payment/confirm",
    response_model=PaymentRead,
    summary="Confirm the money arrived (owning farmer; idempotent)",
    responses={
        200: {"description": "Already confirmed; the original confirmation is returned"},
        403: {"description": "Account lacks the farmer role, or is not this order's farmer"},
        404: {"description": "Order not found or not on this farmer's listings"},
        409: {"description": "No payment reference was submitted, or the order is not payable"},
    },
)
def post_confirm_payment(
    order_id: int,
    farmer: FarmerUser,
    db: DbSession,
    response: Response,
) -> PaymentRead:
    order = lock_order(db, order_id)
    row, changed = confirm_payment(db, order, farmer)
    db.commit()
    db.refresh(row)
    response.status_code = status.HTTP_201_CREATED if changed else status.HTTP_200_OK
    return _read(db, order)
