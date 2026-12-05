"""Order endpoints (Phase 3, extended in Phase 7A).

Buyers/retailers request quantities; farmers confirm (which reserves stock);
either party can cancel before pickup. Delivery lives in ``shipments.py``.

Record-level access matches the Phase 2 convention: resources the caller may not
see report **404**, never 403, so ids of other people's orders are not confirmed.

Phase 7A additions
------------------
* **Idempotent creation** — ``POST /orders`` accepts an ``idempotency_key`` that is
  unique per buyer. A retry after a timeout (or a double tap) returns the order the
  first attempt created, with ``201`` on the first call and ``200`` on a replay.
* **Presentation fields** — every order carries ``viewer_role``, ``next_action`` and
  the listing's ``available_kg`` so the mobile UI can show the one action that role
  may take without a second request.
* **Notifications** — requests, confirmations, cancellations and delivery updates
  notify the right party, once (see ``app.services.notifications``).
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import CurrentUser, DbSession, require_any_role, require_roles
from app.core.order_status import CancelledBy, OrderStatus, ShipmentStatus
from app.core.roles import Role
from app.models.crop_listing import CropListing
from app.models.order import Order, OrderStatusHistory, Shipment, ShipmentEvent
from app.models.order_extras import OrderReceipt
from app.models.payment import OrderPayment
from app.models.user import User
from app.schemas.order import (
    OrderCounts,
    OrderCreate,
    OrderDetail,
    OrderPage,
    OrderRead,
    ShipmentDetail,
    ShipmentRead,
    ShipmentStatusUpdate,
    TransporterAssign,
)
from app.schemas.order_extras import IssueRead, PickupDetailsRead, ReceiptRead
from app.schemas.payment import PaymentRead
from app.services import delivery_ops, storage
from app.services.notifications import notify_order_requested
from app.services.order_extras import issue_counts_for_order, list_issues, pickup_details, receipt_for
from app.services.orders import cancel_order, confirm_order, lock_order, money, record_order_status
from app.services.payments import payment_for, payment_summary
from app.services.presentation import next_action_for, next_status_for, viewer_role
from app.services.shipments import DeliveryProofInput, advance_shipment, assign_transporter

router = APIRouter(tags=["orders"])

BuyerUser = Annotated[User, Depends(require_any_role(Role.BUYER, Role.RETAILER))]
FarmerUser = Annotated[User, Depends(require_roles(Role.FARMER))]
TransporterUser = Annotated[User, Depends(require_roles(Role.TRANSPORTER))]
BuyerOrFarmer = Annotated[User, Depends(require_any_role(Role.BUYER, Role.RETAILER, Role.FARMER))]


def _order_or_404(db: Session, order_id: int) -> Order:
    order = db.get(Order, order_id)
    if order is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Order not found")
    return order


def _viewer_role(user: User, order: Order) -> str:
    """Return the caller's relationship to the order, or raise 404."""
    role = viewer_role(user.id, order)
    if role is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Order not found")
    return role


def _shipment_for(db: Session, order_id: int) -> Shipment | None:
    return db.scalars(select(Shipment).where(Shipment.order_id == order_id)).first()


def _listing_for(db: Session, order: Order) -> CropListing | None:
    return db.get(CropListing, order.listing_id)


def _to_read(
    order: Order,
    shipment: Shipment | None,
    *,
    user_id: int,
    listing: CropListing | None = None,
    role: str | None = None,
    receipt_confirmed: bool = False,
    payment_status: str | None = None,
) -> OrderRead:
    # ``role`` is passed explicitly for transporters, who are neither the farmer nor
    # the buyer but still need their own next action.
    if role is None:
        role = viewer_role(user_id, order)
    data = OrderRead.model_validate(order)
    data.shipment = ShipmentRead.model_validate(shipment) if shipment else None
    data.viewer_role = role
    # Expose the manual-payment status to a party to the sale only (farmer or buyer),
    # matching the detail endpoint; a transporter never sees it.
    if role in ("farmer", "buyer"):
        data.payment_status = payment_status or "unpaid"
    data.next_action = next_action_for(
        order,
        shipment,
        role,
        receipt_confirmed=receipt_confirmed,
        payment_status=payment_status,
    )
    if listing is not None:
        # Date-only booking value, copied verbatim as a YYYY-MM-DD string so no
        # timezone conversion can shift the calendar day.
        data.pickup_date = listing.pickup_date
        data.available_kg = listing.available_kg
        data.listing_quantity_kg = listing.quantity_kg
    return data


def _to_detail(db: Session, order: Order, *, user_id: int) -> OrderDetail:
    shipment = _shipment_for(db, order.id)
    history = db.scalars(
        select(OrderStatusHistory)
        .where(OrderStatusHistory.order_id == order.id)
        .order_by(OrderStatusHistory.id)
    ).all()
    shipment_history = (
        db.scalars(
            select(ShipmentEvent)
            .where(ShipmentEvent.shipment_id == shipment.id)
            .order_by(ShipmentEvent.id)
        ).all()
        if shipment
        else []
    )
    # Read the payment state first: the next action depends on it, and the detail
    # response carries it for both trading parties.
    payment = payment_summary(order, payment_for(db, order.id))
    base = _to_read(
        order,
        shipment,
        user_id=user_id,
        listing=_listing_for(db, order),
        payment_status=payment["status"],
    )
    receipt = receipt_for(db, order.id)
    details = pickup_details(db, order.id)
    if receipt is not None:
        base.next_action = next_action_for(
            order,
            shipment,
            base.viewer_role,
            receipt_confirmed=True,
            payment_status=payment["status"],
        )
    # Issues belong to the two trading parties; a transporter never sees them.
    issues = (
        list_issues(db, order_id=order.id, limit=100, offset=0)[0]
        if user_id in (order.farmer_id, order.buyer_id)
        else []
    )
    return OrderDetail(
        **base.model_dump(),
        history=list(history),
        shipment_history=list(shipment_history),
        receipt=ReceiptRead.model_validate(receipt) if receipt is not None else None,
        pickup_details=PickupDetailsRead.model_validate(details) if details else None,
        issues=[IssueRead.model_validate(i) for i in issues],
        # The transporter is not a party to the sale and must not see money details.
        payment=PaymentRead(**payment) if user_id in (order.farmer_id, order.buyer_id) else None,
        delivery_proof=(
            delivery_ops.proof_read(delivery_ops.proof_for(db, shipment.id))
            if shipment is not None
            and delivery_ops.proof_for(db, shipment.id) is not None
            else None
        ),
    )


def _page(
    db: Session,
    conditions: list,
    user_id: int,
    limit: int,
    offset: int,
) -> OrderPage:
    total = db.scalar(select(func.count()).select_from(Order).where(*conditions)) or 0
    orders = db.scalars(
        select(Order).where(*conditions).order_by(Order.id.desc()).limit(limit).offset(offset)
    ).all()

    # Load shipments and listings for the whole page in one query each, instead of
    # two round trips per order. On a mobile connection to a pooled database this is
    # the difference between one round trip and twenty.
    order_ids = [o.id for o in orders]
    shipments: dict[int, Shipment] = {}
    listings: dict[int, CropListing] = {}
    confirmed_receipts: set[int] = set()
    payment_statuses: dict[int, str] = {}
    if order_ids:
        for shipment in db.scalars(select(Shipment).where(Shipment.order_id.in_(order_ids))):
            shipments[shipment.order_id] = shipment
        listing_ids = {o.listing_id for o in orders}
        for listing in db.scalars(select(CropListing).where(CropListing.id.in_(listing_ids))):
            listings[listing.id] = listing
        confirmed_receipts = set(
            db.scalars(
                select(OrderReceipt.order_id).where(OrderReceipt.order_id.in_(order_ids))
            )
        )
        # One query for the whole page's payment statuses, like shipments above.
        for order_id, payment_status in db.execute(
            select(OrderPayment.order_id, OrderPayment.status).where(
                OrderPayment.order_id.in_(order_ids)
            )
        ):
            payment_statuses[order_id] = payment_status

    items = [
        _to_read(
            order,
            shipments.get(order.id),
            user_id=user_id,
            listing=listings.get(order.listing_id),
            receipt_confirmed=order.id in confirmed_receipts,
            payment_status=payment_statuses.get(order.id, "unpaid"),
        )
        for order in orders
    ]
    return OrderPage(
        items=items,
        total=total,
        limit=limit,
        offset=offset,
        issue_counts=issue_counts_for_order(db, order_ids),
    )


def _action_counts(db: Session, farmer_id: int) -> tuple[int, int]:
    """How many orders need this farmer right now: to review, and to assign.

    Counted in SQL (and served by the orders indexes) so the farmer dashboard gets
    its attention numbers in the same request as the list, never a stale zero.
    """
    rows = db.execute(
        select(Order.status, func.count())
        .where(
            Order.farmer_id == farmer_id,
            Order.status.in_([OrderStatus.REQUESTED.value, OrderStatus.CONFIRMED.value]),
        )
        .group_by(Order.status)
    ).all()
    by_status = {status_value: count for status_value, count in rows}
    # A confirmed order still needs a transporter until a shipment exists.
    needs_assignment = db.scalar(
        select(func.count())
        .select_from(Order)
        .where(
            Order.farmer_id == farmer_id,
            Order.status == OrderStatus.CONFIRMED.value,
            ~select(Shipment.id).where(Shipment.order_id == Order.id).exists(),
        )
    ) or 0
    return by_status.get(OrderStatus.REQUESTED.value, 0), needs_assignment


@router.get(
    "/orders/received/counts",
    response_model=OrderCounts,
    summary="Attention counts for a farmer: requests to review, orders to assign",
)
def received_counts(farmer: FarmerUser, db: DbSession) -> OrderCounts:
    pending, to_assign = _action_counts(db, farmer.id)
    return OrderCounts(pending=pending, to_assign=to_assign)


# --- buyer / retailer -------------------------------------------------------


@router.post(
    "/orders",
    response_model=OrderRead,
    status_code=status.HTTP_201_CREATED,
    summary="Request a quantity from a listing (buyers and retailers)",
    responses={
        200: {"description": "Replay of an idempotent request; returns the original order"},
        403: {"description": "Account lacks a buyer or retailer role"},
        404: {"description": "Listing not found or not active"},
        409: {"description": "Listing is closed"},
        422: {"description": "Quantity would leave no stock to order"},
    },
)
def request_order(
    payload: OrderCreate, buyer: BuyerUser, db: DbSession, response: Response
) -> OrderRead:
    # Idempotency: the same buyer + key always resolves to the same order, so a
    # retry after a timeout or a double tap can never create a duplicate.
    if payload.idempotency_key is not None:
        existing = db.scalars(
            select(Order).where(
                Order.buyer_id == buyer.id,
                Order.idempotency_key == payload.idempotency_key,
            )
        ).first()
        if existing is not None:
            response.status_code = status.HTTP_200_OK
            return _to_read(
                existing,
                _shipment_for(db, existing.id),
                user_id=buyer.id,
                listing=_listing_for(db, existing),
            )

    listing = db.get(CropListing, payload.listing_id)
    if listing is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Listing not found")
    if listing.status != "active":
        raise HTTPException(status.HTTP_409_CONFLICT, detail="Listing is closed")

    quantity_kg = payload.quantity_kg
    # A request does not reserve stock, but it must be satisfiable when placed.
    if quantity_kg > listing.available_kg:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                f"Requested {quantity_kg} kg but only {listing.available_kg} kg is available "
                "on this listing"
            ),
        )

    order = Order(
        listing_id=listing.id,
        farmer_id=listing.farmer_id,
        buyer_id=buyer.id,
        crop=listing.crop,
        grade=listing.grade,
        district=listing.district,
        quantity_kg=quantity_kg,
        # Snapshot the price shown right now.
        price_per_kg=listing.price_per_kg,
        total_amount=money(quantity_kg * listing.price_per_kg),
        status=OrderStatus.REQUESTED.value,
        idempotency_key=payload.idempotency_key,
    )
    db.add(order)
    try:
        db.flush()
    except IntegrityError:
        # Two identical requests raced past the lookup above: both saw no order, and the
        # unique ``(buyer_id, idempotency_key)`` let only one insert through. The stored
        # order is the answer for both, so return it as the replay rather than letting the
        # constraint surface as a 500. Same handling as ``services.shop.request_order``.
        db.rollback()
        existing = (
            db.scalars(
                select(Order).where(
                    Order.buyer_id == buyer.id,
                    Order.idempotency_key == payload.idempotency_key,
                )
            ).first()
            if payload.idempotency_key is not None
            else None
        )
        if existing is None:  # pragma: no cover - only reachable on a lost insert
            raise
        response.status_code = status.HTTP_200_OK
        return _to_read(
            existing,
            _shipment_for(db, existing.id),
            user_id=buyer.id,
            listing=_listing_for(db, existing),
        )
    record_order_status(
        db,
        order,
        from_status=None,
        to_status=OrderStatus.REQUESTED.value,
        actor=buyer,
        actor_role="buyer",
    )
    notify_order_requested(db, order)
    db.commit()
    db.refresh(order)
    return _to_read(order, None, user_id=buyer.id, listing=listing)


@router.get(
    "/orders/mine",
    response_model=OrderPage,
    summary="List the current buyer's or retailer's own orders",
)
def my_orders(
    buyer: BuyerUser,
    db: DbSession,
    status_filter: Annotated[OrderStatus | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> OrderPage:
    conditions = [Order.buyer_id == buyer.id]
    if status_filter:
        conditions.append(Order.status == status_filter.value)
    return _page(db, conditions, buyer.id, limit, offset)


# --- farmer -----------------------------------------------------------------


@router.get(
    "/orders/received",
    response_model=OrderPage,
    summary="List orders placed against the current farmer's listings",
)
def received_orders(
    farmer: FarmerUser,
    db: DbSession,
    status_filter: Annotated[OrderStatus | None, Query(alias="status")] = None,
    listing_id: Annotated[int | None, Query(gt=0)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> OrderPage:
    conditions = [Order.farmer_id == farmer.id]
    if status_filter:
        conditions.append(Order.status == status_filter.value)
    if listing_id:
        conditions.append(Order.listing_id == listing_id)
    page = _page(db, conditions, farmer.id, limit, offset)
    pending, to_assign = _action_counts(db, farmer.id)
    page.counts = OrderCounts(pending=pending, to_assign=to_assign)
    return page


@router.post(
    "/orders/{order_id}/confirm",
    response_model=OrderDetail,
    summary="Confirm an order and reserve its stock (owning farmer only)",
    responses={
        404: {"description": "Order not found or not on this farmer's listings"},
        409: {"description": "Insufficient stock, listing closed, or invalid order state"},
    },
)
def confirm(order_id: int, farmer: FarmerUser, db: DbSession) -> OrderDetail:
    # Lock the order first so two confirmations cannot both pass the state check.
    order = lock_order(db, order_id)
    if order.farmer_id != farmer.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Order not found")

    confirm_order(db, order, farmer)
    db.commit()
    db.refresh(order)
    return _to_detail(db, order, user_id=farmer.id)


@router.post(
    "/orders/{order_id}/cancel",
    response_model=OrderDetail,
    summary="Cancel an order before pickup (buyer or owning farmer)",
    responses={
        404: {"description": "Order not found or not visible to the caller"},
        409: {"description": "Already cancelled/completed, or goods already picked up"},
    },
)
def cancel(order_id: int, current_user: BuyerOrFarmer, db: DbSession) -> OrderDetail:
    order = lock_order(db, order_id)
    role = _viewer_role(current_user, order)
    cancelled_by = CancelledBy.FARMER if role == "farmer" else CancelledBy.BUYER

    cancel_order(db, order, current_user, cancelled_by)
    db.commit()
    db.refresh(order)
    return _to_detail(db, order, user_id=current_user.id)


# --- shipment assignment ----------------------------------------------------


@router.post(
    "/orders/{order_id}/shipment",
    response_model=ShipmentRead,
    status_code=status.HTTP_201_CREATED,
    summary="Assign a transporter to a confirmed order (owning farmer only)",
    responses={
        404: {"description": "Order not found, not owned by the farmer, or transporter not found"},
        409: {"description": "Order not confirmed, or already has a shipment"},
    },
)
def assign_shipment(
    order_id: int, payload: TransporterAssign, farmer: FarmerUser, db: DbSession
) -> Shipment:
    order = lock_order(db, order_id)
    if order.farmer_id != farmer.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Order not found")

    transporter = db.get(User, payload.transporter_id)
    if transporter is None or not transporter.has_role(Role.TRANSPORTER):
        # 422 rather than 404: the problem is the submitted id, not the order.
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="transporter_id must reference an account with the 'transporter' role",
        )

    shipment = assign_transporter(db, order, transporter, farmer)
    db.commit()
    db.refresh(shipment)
    return shipment


# --- shared reads -----------------------------------------------------------


@router.get(
    "/orders/{order_id}",
    response_model=OrderDetail,
    summary="Read one order with its status history (buyer or owning farmer)",
    responses={404: {"description": "Order not found or not visible to the caller"}},
)
def read_order(order_id: int, current_user: BuyerOrFarmer, db: DbSession) -> OrderDetail:
    order = _order_or_404(db, order_id)
    _viewer_role(current_user, order)
    return _to_detail(db, order, user_id=current_user.id)


# --- transporter ------------------------------------------------------------


@router.get(
    "/shipments/mine",
    response_model=OrderPage,
    summary="List shipments assigned to the current transporter",
)
def my_shipments(
    transporter: TransporterUser,
    db: DbSession,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> OrderPage:
    base = (
        select(Order)
        .join(Shipment, Shipment.order_id == Order.id)
        .where(Shipment.transporter_id == transporter.id)
    )
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    orders = db.scalars(base.order_by(Order.id.desc()).limit(limit).offset(offset)).all()
    items = [
        _to_read(
            o,
            _shipment_for(db, o.id),
            user_id=transporter.id,
            listing=_listing_for(db, o),
            role="transporter",
        )
        for o in orders
    ]
    return OrderPage(items=items, total=total, limit=limit, offset=offset)


def _shipment_visible(user: User, shipment: Shipment, order: Order) -> str:
    if shipment.transporter_id == user.id:
        return "transporter"
    if order.farmer_id == user.id or order.buyer_id == user.id:
        return "viewer"
    raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Shipment not found")


def _proof_input(
    db: Session, *, order: Order, payload: ShipmentStatusUpdate
) -> DeliveryProofInput | None:
    """Validate and package the optional delivery proof sent with ``delivered``.

    The photo path must be one this order's proof upload ticket could have produced
    (``proofs/<order>/<shipment>/…``), and the stored object is re-checked server-side:
    the client cannot point the proof at an arbitrary file.
    """
    if not payload.proof_storage_path:
        return None if payload.delivery_note is None else DeliveryProofInput(note=payload.delivery_note)

    path = payload.proof_storage_path
    if not path.startswith(f"proofs/{order.id}/") or ".." in path:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="proof_storage_path does not belong to this order",
        )
    storage.require_proof_storage()
    try:
        mime_type, size = delivery_ops.verify_photo(path)
    except delivery_ops.storage.StorageError as exc:  # pragma: no cover - network
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail=f"Storage error: {exc}") from exc
    return DeliveryProofInput(
        note=payload.delivery_note,
        storage_path=path,
        mime_type=mime_type,
        size_bytes=size,
    )


def _shipment_detail(db: Session, shipment: Shipment, order: Order) -> ShipmentDetail:
    history = db.scalars(
        select(ShipmentEvent)
        .where(ShipmentEvent.shipment_id == shipment.id)
        .order_by(ShipmentEvent.id)
    ).all()
    listing = db.get(CropListing, order.listing_id)
    details = pickup_details(db, order.id)
    receipt = receipt_for(db, order.id)
    proof = delivery_ops.proof_for(db, shipment.id)
    return ShipmentDetail(
        shipment=ShipmentRead.model_validate(shipment),
        order_id=order.id,
        crop=order.crop,
        grade=order.grade,
        district=order.district,
        quantity_kg=order.quantity_kg,
        pickup_date=listing.pickup_date if listing else None,
        history=list(history),
        next_status=next_status_for(shipment),
        pickup_details=PickupDetailsRead.model_validate(details) if details else None,
        receipt_confirmed_at=receipt.confirmed_at if receipt else None,
        delivery_proof=delivery_ops.proof_read(proof) if proof is not None else None,
    )


@router.get(
    "/shipments/{shipment_id}",
    response_model=ShipmentDetail,
    summary="Read a shipment and its history (transporter, farmer, or buyer)",
    responses={404: {"description": "Shipment not found or not visible to the caller"}},
)
def read_shipment(shipment_id: int, current_user: CurrentUser, db: DbSession) -> ShipmentDetail:
    shipment = db.get(Shipment, shipment_id)
    if shipment is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Shipment not found")
    order = _order_or_404(db, shipment.order_id)
    _shipment_visible(current_user, shipment, order)
    return _shipment_detail(db, shipment, order)


@router.patch(
    "/shipments/{shipment_id}/status",
    response_model=ShipmentDetail,
    summary="Advance a shipment one step (assigned transporter only)",
    responses={
        404: {"description": "Shipment not found or not assigned to the caller"},
        409: {"description": "Invalid transition, or shipment already terminal"},
    },
)
def update_shipment_status(
    shipment_id: int, payload: ShipmentStatusUpdate, transporter: TransporterUser, db: DbSession
) -> ShipmentDetail:
    # Lock in the same global order as cancellation: **order row, then shipment row**.
    # Delivery now also writes a notification whose foreign key references the order,
    # so taking the shipment lock first would invert the order and deadlock a
    # concurrent cancel (which holds the order and waits for the shipment).
    peek = db.get(Shipment, shipment_id)
    if peek is None or peek.transporter_id != transporter.id:
        # Only the assigned transporter may post updates; others get 404.
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Shipment not found")
    lock_order(db, peek.order_id)

    shipment = db.scalars(
        select(Shipment).where(Shipment.id == shipment_id).with_for_update()
    ).first()
    if shipment is None:  # pragma: no cover - deleted between the two reads
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Shipment not found")
    if shipment.transporter_id != transporter.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Shipment not found")

    proof = None
    if payload.status == ShipmentStatus.DELIVERED:
        proof = _proof_input(db, order=_order_or_404(db, shipment.order_id), payload=payload)

    advance_shipment(db, shipment, payload.status, transporter, proof=proof)
    db.commit()
    db.refresh(shipment)

    order = _order_or_404(db, shipment.order_id)
    return _shipment_detail(db, shipment, order)
