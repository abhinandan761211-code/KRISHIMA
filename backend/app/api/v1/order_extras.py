"""Pickup details, buyer receipt and order issues (Phase 8A).

All three hang off one order, so they live next to the order endpoints but in their
own module. Access is order-level and per action:

| Action | Who |
| --- | --- |
| set / edit pickup details | the owning farmer |
| read pickup details | owning farmer, buyer, assigned transporter (others 404) |
| confirm receipt | the buyer, after delivery (farmer/transporter 403) |
| report an issue | the buyer |
| respond to an issue | the owning farmer |
| close an issue | the buyer |
| read issues | owning farmer or buyer (others 404) |

Instants are returned as timezone-aware ISO strings; the clients render them in
India time. Every mutation locks the order row (the same global order → shipment
lock order used by cancel and delivery) so it cannot interleave with a cancel or a
pickup.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from app.api.deps import CurrentUser, DbSession, require_roles
from app.core.roles import Role
from app.models.order import Order, Shipment
from app.models.order_extras import OrderIssue
from app.models.user import User
from app.schemas.order_extras import (
    IssueCreate,
    IssuePage,
    IssueRead,
    IssueRespond,
    PickupDetailsRead,
    PickupDetailsWrite,
    ReceiptRead,
    ReceiptWrite,
)
from app.services.order_extras import (
    CallerRole,
    caller_role_for,
    close_issue,
    confirm_receipt,
    list_issues,
    lock_issue,
    pickup_details,
    receipt_for,
    report_issue,
    respond_to_issue,
    set_pickup_details,
    shipment_for,
)
from app.services.orders import lock_order
from app.services import addresses

router = APIRouter(tags=["order extras"])

FarmerUser = Annotated[User, Depends(require_roles(Role.FARMER))]


def _order_or_404(db: DbSession, order_id: int) -> Order:
    order = db.get(Order, order_id)
    if order is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Order not found")
    return order


def _caller_or_404(
    user: User, order: Order, shipment: Shipment | None, *, allow_transporter: bool = True
) -> CallerRole:
    """Return the caller's relationship to the order, or 404 if it is not theirs."""
    role = caller_role_for(user, order, shipment)
    if role is CallerRole.OTHER or (role is CallerRole.TRANSPORTER and not allow_transporter):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Order not found")
    return role


# --- pickup details ---------------------------------------------------------


@router.put(
    "/orders/{order_id}/pickup-details",
    response_model=PickupDetailsRead,
    summary="Set or replace the pickup details (owning farmer, before pickup)",
    responses={
        403: {"description": "Account lacks the farmer role"},
        404: {"description": "Order not found or not on this farmer's listings"},
        409: {"description": "Order cancelled, or goods already picked up"},
        422: {"description": "Window invalid (pickup_to not after pickup_from) or address missing"},
    },
)
def put_pickup_details(
    order_id: int,
    payload: PickupDetailsWrite,
    farmer: FarmerUser,
    db: DbSession,
) -> PickupDetailsRead:
    order = lock_order(db, order_id)
    if order.farmer_id != farmer.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Order not found")

    address = payload.address
    contact_note = payload.contact_note
    source_address_id: int | None = None

    if payload.saved_address_id is not None:
        # Ownership is enforced here: another account's address is a 404.
        saved = addresses.owned_address(db, payload.saved_address_id, farmer)
        # Copy the fields onto the order now. The saved address is never consulted again
        # for this pickup, so editing it later cannot rewrite these details.
        rendered, rendered_note = addresses.address_lines(saved)
        address = rendered
        # An explicit contact_note in the request wins; otherwise use the saved contact.
        contact_note = payload.contact_note or rendered_note
        source_address_id = saved.id

    if not address or len(address.strip()) < 3:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Provide an address, or a saved_address_id to copy one from",
        )

    details, _changed, _revision = set_pickup_details(
        db,
        order,
        farmer,
        pickup_from=payload.pickup_from,
        pickup_to=payload.pickup_to,
        address=address,
        contact_note=contact_note,
        source_address_id=source_address_id,
    )
    db.commit()
    db.refresh(details)
    return PickupDetailsRead.model_validate(details)


@router.get(
    "/orders/{order_id}/pickup-details",
    response_model=PickupDetailsRead,
    summary="Read the pickup details (farmer, buyer or assigned transporter)",
    responses={404: {"description": "No pickup details, or order not visible to the caller"}},
)
def get_pickup_details(order_id: int, current_user: CurrentUser, db: DbSession) -> PickupDetailsRead:
    order = _order_or_404(db, order_id)
    shipment = shipment_for(db, order.id)
    _caller_or_404(current_user, order, shipment)
    details = pickup_details(db, order.id)
    if details is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, detail="The farmer has not set pickup details yet"
        )
    return PickupDetailsRead.model_validate(details)


# --- receipt ----------------------------------------------------------------


@router.get(
    "/orders/{order_id}/receipt",
    response_model=ReceiptRead | None,
    summary="Read the buyer's receipt for an order (farmer, buyer or transporter)",
)
def get_receipt(order_id: int, current_user: CurrentUser, db: DbSession) -> ReceiptRead | None:
    order = _order_or_404(db, order_id)
    _caller_or_404(current_user, order, shipment_for(db, order.id))
    receipt = receipt_for(db, order.id)
    return ReceiptRead.model_validate(receipt) if receipt is not None else None


@router.post(
    "/orders/{order_id}/receipt",
    response_model=ReceiptRead,
    summary="Confirm the goods were received (buyer, after delivery; idempotent)",
    responses={
        200: {"description": "A receipt already existed; the original is returned unchanged"},
        403: {"description": "Only the buyer can confirm receipt"},
        404: {"description": "Order not found or not the caller's order"},
        409: {"description": "The shipment has not been delivered yet"},
    },
)
def post_receipt(
    order_id: int, current_user: CurrentUser, db: DbSession, response: Response
) -> ReceiptRead:
    # Same lock order as cancel / delivery: the order row first.
    order = lock_order(db, order_id)
    receipt, created = confirm_receipt(db, order, current_user, note=None)
    db.commit()
    db.refresh(receipt)
    response.status_code = status.HTTP_201_CREATED if created else status.HTTP_200_OK
    return ReceiptRead.model_validate(receipt)


@router.patch(
    "/orders/{order_id}/receipt",
    response_model=ReceiptRead,
    summary="Confirm receipt with an optional note (buyer, after delivery; idempotent)",
    responses={
        403: {"description": "Only the buyer can confirm receipt"},
        404: {"description": "Order not found or not the caller's order"},
        409: {"description": "The shipment has not been delivered yet"},
    },
)
def patch_receipt(
    order_id: int,
    payload: ReceiptWrite,
    current_user: CurrentUser,
    db: DbSession,
    response: Response,
) -> ReceiptRead:
    order = lock_order(db, order_id)
    receipt, created = confirm_receipt(db, order, current_user, note=payload.note)
    db.commit()
    db.refresh(receipt)
    response.status_code = status.HTTP_201_CREATED if created else status.HTTP_200_OK
    return ReceiptRead.model_validate(receipt)


# --- issues -----------------------------------------------------------------


@router.get(
    "/orders/{order_id}/issues",
    response_model=IssuePage,
    summary="Issues reported on an order (buyer or owning farmer)",
    responses={404: {"description": "Order not found or not visible to the caller"}},
)
def order_issues(
    order_id: int,
    current_user: CurrentUser,
    db: DbSession,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> IssuePage:
    order = _order_or_404(db, order_id)
    _caller_or_404(current_user, order, shipment_for(db, order.id), allow_transporter=False)
    items, total = list_issues(db, order_id=order.id, limit=limit, offset=offset)
    return IssuePage(
        items=[IssueRead.model_validate(i) for i in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/orders/{order_id}/issues",
    response_model=IssueRead,
    status_code=status.HTTP_201_CREATED,
    summary="Report a problem with an order (buyer)",
    responses={
        200: {"description": "The same issue is already open; it is returned unchanged"},
        404: {"description": "Order not found or not the caller's order"},
        409: {"description": "Order not confirmed/delivered, or a different issue is already open"},
        422: {"description": "Invalid category or a shortfall that does not fit the order"},
    },
)
def create_issue(
    order_id: int, payload: IssueCreate, current_user: CurrentUser, db: DbSession, response: Response
) -> IssueRead:
    order = lock_order(db, order_id)
    issue, created = report_issue(
        db,
        order,
        current_user,
        category=payload.category,
        description=payload.description,
        quantity_short_kg=payload.quantity_short_kg,
    )
    db.commit()
    db.refresh(issue)
    response.status_code = status.HTTP_201_CREATED if created else status.HTTP_200_OK
    return IssueRead.model_validate(issue)


@router.get(
    "/issues/{issue_id}",
    response_model=IssueRead,
    summary="Read one issue (its buyer or the owning farmer)",
    responses={404: {"description": "Issue not found or not visible to the caller"}},
)
def read_issue(issue_id: int, current_user: CurrentUser, db: DbSession) -> IssueRead:
    issue = db.get(OrderIssue, issue_id)
    if issue is None or current_user.id not in (issue.buyer_id, issue.farmer_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Issue not found")
    return IssueRead.model_validate(issue)


@router.post(
    "/issues/{issue_id}/respond",
    response_model=IssueRead,
    summary="Respond to an issue (owning farmer, once)",
    responses={
        403: {"description": "Account lacks the farmer role"},
        404: {"description": "Issue not found or not on this farmer's orders"},
        409: {"description": "Already responded with different text, or the issue is closed"},
    },
)
def respond(
    issue_id: int,
    payload: IssueRespond,
    farmer: FarmerUser,
    db: DbSession,
) -> IssueRead:
    issue = lock_issue(db, issue_id)
    if issue.farmer_id != farmer.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Issue not found")
    order = _order_or_404(db, issue.order_id)
    respond_to_issue(db, issue, order, farmer, response=payload.response)
    db.commit()
    db.refresh(issue)
    return IssueRead.model_validate(issue)


@router.post(
    "/issues/{issue_id}/close",
    response_model=IssueRead,
    summary="Close an issue once resolved (its buyer; idempotent)",
    responses={404: {"description": "Issue not found or not the caller's issue"}},
)
def close(issue_id: int, current_user: CurrentUser, db: DbSession) -> IssueRead:
    issue = lock_issue(db, issue_id)
    if issue.buyer_id != current_user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Issue not found")
    order = _order_or_404(db, issue.order_id)
    close_issue(db, issue, order, current_user)
    db.commit()
    db.refresh(issue)
    return IssueRead.model_validate(issue)
