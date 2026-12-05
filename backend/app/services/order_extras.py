"""Pickup details, buyer receipt and order issues (Phase 8A).

Access rules follow the project convention: a resource the caller may not touch is a
**404**, not a 403, except where the caller clearly *is* allowed to act on the order
but not this way (e.g. the farmer confirming a receipt) — those are honest 403s using
``CallerRole``.

Concurrency / idempotency
-------------------------
* **Receipt** — ``UNIQUE (order_id)`` on ``order_receipts``. Two taps (even racing on
  two connections) insert once; the loser re-reads the winner's row and returns it
  with ``200``. The receipt never changes an order or a stock quantity: delivery
  already completed the order in Phase 3 and stock stays deducted.
* **Pickup details** — ``SELECT ... FOR UPDATE`` on ``order_pickup_details`` (or on
  the order when the row does not exist yet) so two simultaneous first writes cannot
  both insert into the unique row.
* **Issues** — a partial unique index allows one *live* issue per order
  (``status <> 'closed'``). A duplicate report is a ``409`` that names the open
  issue, and the UI links to it rather than offering a second thread.
"""

from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.order_extras import (
    ISSUE_REPORTABLE_ORDER_STATUSES,
    IssueCategory,
    IssueStatus,
    validate_issue_report,
)
from app.core.order_status import OrderStatus, ShipmentStatus
from app.models.order import Order, Shipment
from app.models.order_extras import (
    OrderIssue,
    OrderPickupDetails,
    OrderPickupDetailsHistory,
    OrderReceipt,
)
from app.models.user import User
from app.services.notifications import (
    notify_issue_closed,
    notify_issue_reported,
    notify_issue_responded,
    notify_pickup_details,
    notify_receipt_confirmed,
)


class CallerRole(StrEnum):
    FARMER = "farmer"
    BUYER = "buyer"
    TRANSPORTER = "transporter"
    OTHER = "other"


def caller_role_for(user: User, order: Order, shipment: Shipment | None) -> CallerRole:
    if order.farmer_id == user.id:
        return CallerRole.FARMER
    if order.buyer_id == user.id:
        return CallerRole.BUYER
    if shipment is not None and shipment.transporter_id == user.id:
        return CallerRole.TRANSPORTER
    return CallerRole.OTHER


def _not_found(detail: str = "Order not found") -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, detail=detail)


def _forbidden(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_403_FORBIDDEN, detail=detail)


def shipment_for(db: Session, order_id: int) -> Shipment | None:
    return db.scalars(select(Shipment).where(Shipment.order_id == order_id)).first()


def pickup_details(db: Session, order_id: int) -> OrderPickupDetails | None:
    return db.scalars(
        select(OrderPickupDetails).where(OrderPickupDetails.order_id == order_id)
    ).first()


def receipt_for(db: Session, order_id: int) -> OrderReceipt | None:
    return db.scalars(select(OrderReceipt).where(OrderReceipt.order_id == order_id)).first()


# --- pickup details ---------------------------------------------------------


def _pickup_editable_or_error(order: Order, shipment: Shipment | None) -> None:
    if order.status == OrderStatus.CANCELLED.value:
        raise HTTPException(
            status.HTTP_409_CONFLICT, detail="Order was cancelled; there is no pickup"
        )
    if shipment is not None and shipment.status != ShipmentStatus.ASSIGNED.value:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail=(
                "The goods are already picked up; pickup details can no longer be changed"
            ),
        )


def set_pickup_details(
    db: Session,
    order: Order,
    farmer: User,
    *,
    pickup_from: datetime,
    pickup_to: datetime,
    address: str,
    contact_note: str | None,
    source_address_id: int | None = None,
) -> tuple[OrderPickupDetails, bool, int]:
    """Create or replace the pickup details. Returns ``(details, changed, revision)``.

    ``address`` and ``contact_note`` are already-resolved **text**: when the farmer picked
    a saved address, the route copied its fields into them before calling this. The order
    therefore stores the details it was given, and editing the saved address afterwards
    cannot change this pickup. ``source_address_id`` only records provenance.

    The caller holds the order row lock (``lock_order``), so two farmers editing at
    once serialise. ``revision`` is the number of history rows, used by the
    notification event key.
    """
    shipment = shipment_for(db, order.id)
    _pickup_editable_or_error(order, shipment)

    existing = db.scalars(
        select(OrderPickupDetails)
        .where(OrderPickupDetails.order_id == order.id)
        .with_for_update()
    ).first()

    changed = existing is not None
    previous_from = existing.pickup_from if existing is not None else None

    if existing is None:
        existing = OrderPickupDetails(
            order_id=order.id,
            farmer_id=farmer.id,
            pickup_from=pickup_from,
            pickup_to=pickup_to,
            address=address,
            contact_note=contact_note,
            source_address_id=source_address_id,
        )
        db.add(existing)
        db.flush()
    else:
        existing.pickup_from = pickup_from
        existing.pickup_to = pickup_to
        existing.address = address
        existing.contact_note = contact_note
        existing.source_address_id = source_address_id
        db.flush()

    db.add(
        OrderPickupDetailsHistory(
            order_id=order.id,
            pickup_from=pickup_from,
            pickup_to=pickup_to,
            address=address,
            contact_note=contact_note,
            previous_pickup_from=previous_from,
            changed_by=farmer.id,
        )
    )
    db.flush()
    revision = db.scalar(
        select(func.count())
        .select_from(OrderPickupDetailsHistory)
        .where(OrderPickupDetailsHistory.order_id == order.id)
    ) or 0

    notify_pickup_details(
        db, order, shipment=shipment, revision=revision, changed=changed
    )
    return existing, changed, revision


# --- buyer receipt ----------------------------------------------------------


def confirm_receipt(
    db: Session, order: Order, buyer: User, *, note: str | None
) -> tuple[OrderReceipt, bool]:
    """The buyer confirms the goods arrived. Returns ``(receipt, created)``.

    Reuses the Phase 3 state machine instead of inventing a new one: delivery already
    moved the order to ``completed``, and nothing here touches the order or its stock.
    ``created`` is False when a receipt already existed (a double tap or retry), in
    which case the stored receipt is returned unchanged.

    No row lock is taken on purpose: the caller has already locked the order (which
    is the same lock a cancel or a pickup takes), so the uniqueness constraint is
    what resolves two taps, and a losing ``IntegrityError`` only discards this
    statement's savepoint — the rest of the request is untouched.
    """
    shipment = shipment_for(db, order.id)
    role = caller_role_for(buyer, order, shipment)
    if role is CallerRole.FARMER:
        raise _forbidden("Only the buyer can confirm receipt of the goods")
    if role is CallerRole.TRANSPORTER:
        raise _forbidden("Only the buyer can confirm receipt of the goods")
    if role is not CallerRole.BUYER:
        raise _not_found()

    # Existing first: a retry must succeed even if the world changed around it.
    existing = receipt_for(db, order.id)
    if existing is not None:
        return existing, False

    if shipment is None or shipment.status != ShipmentStatus.DELIVERED.value:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail="The shipment has not been delivered yet; there is nothing to confirm",
        )
    if order.status != OrderStatus.COMPLETED.value:
        raise HTTPException(
            status.HTTP_409_CONFLICT, detail="The order is not completed yet"
        )

    receipt = OrderReceipt(order_id=order.id, buyer_id=buyer.id, note=note)
    db.add(receipt)
    try:
        db.flush()
    except IntegrityError:
        # Another tap won the unique race. Roll back to the savepoint so this
        # session is usable, then return the row that won.
        db.rollback()
        won = receipt_for(db, order.id)
        if won is None:  # pragma: no cover - only possible if the row was deleted
            raise
        return won, False

    notify_receipt_confirmed(
        db,
        order,
        shipment=shipment,
        transporter=shipment.transporter_id if shipment is not None else None,
    )
    return receipt, True


# --- order issues -----------------------------------------------------------


def list_issues(
    db: Session,
    *,
    order_id: int,
    limit: int,
    offset: int,
) -> tuple[list[OrderIssue], int]:
    base = select(OrderIssue).where(OrderIssue.order_id == order_id)
    total = db.scalar(select(func.count()).select_from(OrderIssue).where(OrderIssue.order_id == order_id)) or 0
    items = db.scalars(base.order_by(OrderIssue.id.desc()).limit(limit).offset(offset)).all()
    return list(items), total


def report_issue(
    db: Session,
    order: Order,
    buyer: User,
    *,
    category: IssueCategory,
    description: str,
    quantity_short_kg: Decimal | None,
) -> tuple[OrderIssue, bool]:
    """Create an issue for this order. Returns ``(issue, created)``.

    A retry is deduplicated by the one-live-issue rule rather than an idempotency key:
    if an identical (category, description, shortfall) issue is already live, it is
    returned with ``created=False`` instead of a 409, so a retried tap on a weak
    network is harmless. A *different* live issue is a ``409`` that names it.
    """
    if order.buyer_id != buyer.id:
        raise _not_found()

    try:
        validate_issue_report(
            category=category,
            reported_kg=quantity_short_kg,
            order_quantity_kg=order.quantity_kg,
        )
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc

    if order.status not in ISSUE_REPORTABLE_ORDER_STATUSES:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail=(
                f"Issues can only be reported for a confirmed or delivered order "
                f"(order is '{order.status}')"
            ),
        )

    live = db.scalars(
        select(OrderIssue)
        .where(OrderIssue.order_id == order.id, OrderIssue.status != IssueStatus.CLOSED.value)
        .with_for_update()
    ).first()
    if live is not None:
        same = (
            live.category == category.value
            and live.description.strip() == description
            and live.quantity_short_kg == quantity_short_kg
        )
        if same:
            return live, False
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail=f"Issue #{live.id} is already open for this order ({live.category})",
        )

    issue = OrderIssue(
        order_id=order.id,
        buyer_id=buyer.id,
        farmer_id=order.farmer_id,
        category=category.value,
        description=description,
        quantity_short_kg=quantity_short_kg,
        status=IssueStatus.OPEN.value,
    )
    db.add(issue)
    try:
        db.flush()
    except IntegrityError:
        # A concurrent insert beat the partial unique index; roll back to the
        # savepoint and resolve to the winner if it is the same report.
        db.rollback()
        won = db.scalars(
            select(OrderIssue).where(
                OrderIssue.order_id == order.id, OrderIssue.status != IssueStatus.CLOSED.value
            )
        ).first()
        if won is None:  # pragma: no cover - deleted between insert and retry
            raise
        if (
            won.category == category.value
            and won.description.strip() == description
            and won.quantity_short_kg == quantity_short_kg
        ):
            return won, False
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail=f"Issue #{won.id} is already open for this order ({won.category})",
        ) from None

    notify_issue_reported(db, order, issue_id=issue.id, category=issue.category)
    db.flush()
    return issue, True


def lock_issue(db: Session, issue_id: int) -> OrderIssue:
    issue = db.scalars(
        select(OrderIssue).where(OrderIssue.id == issue_id).with_for_update()
    ).first()
    if issue is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Issue not found")
    return issue


def respond_to_issue(db: Session, issue: OrderIssue, order: Order, farmer: User, *, response: str) -> OrderIssue:
    """The owning farmer replies once. Re-sending the same text is idempotent."""
    if issue.farmer_id != farmer.id:
        raise _not_found("Issue not found")
    if issue.status == IssueStatus.CLOSED.value:
        raise HTTPException(
            status.HTTP_409_CONFLICT, detail="The buyer has already closed this issue"
        )
    if issue.status == IssueStatus.RESPONDED.value:
        if (issue.response or "").strip() == response:
            return issue
        raise HTTPException(
            status.HTTP_409_CONFLICT, detail="You have already responded to this issue"
        )

    issue.response = response
    issue.responded_by = farmer.id
    issue.responded_at = datetime.now(UTC)
    issue.status = IssueStatus.RESPONDED.value
    notify_issue_responded(db, order, issue_id=issue.id, category=issue.category)
    db.flush()
    return issue


def close_issue(db: Session, issue: OrderIssue, order: Order, buyer: User) -> tuple[OrderIssue, bool]:
    """The buyer closes the issue once satisfied. Returns ``(issue, closed_now)``."""
    if issue.buyer_id != buyer.id:
        raise _not_found("Issue not found")
    if issue.status == IssueStatus.CLOSED.value:
        return issue, False
    issue.status = IssueStatus.CLOSED.value
    issue.closed_by = buyer.id
    issue.closed_at = datetime.now(UTC)
    notify_issue_closed(db, order, issue_id=issue.id, category=issue.category)
    db.flush()
    return issue, True


def issue_counts_for_order(db: Session, order_ids: list[int]) -> dict[int, int]:
    """Live (open or responded) issue counts, for the order list badges."""
    if not order_ids:
        return {}
    rows = db.execute(
        select(OrderIssue.order_id, func.count())
        .where(
            OrderIssue.order_id.in_(order_ids),
            OrderIssue.status != IssueStatus.CLOSED.value,
        )
        .group_by(OrderIssue.order_id)
    ).all()
    return {order_id: count for order_id, count in rows}
