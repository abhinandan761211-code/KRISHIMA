"""Pilot feedback and the read-only support desk (Phase 9).

Two separate concerns live here:

* **Feedback** — any signed-in account may write it about itself, optionally pointing
  at one of *its own* orders. Only the author (``/feedback/mine``) and the configured
  pilot operator (``/support/feedback``) can read it.
* **Support desk** — the operator's view over feedback and over existing buyer issues.
  It is **read-only** for issues: the buyer→farmer→close flow in
  ``app.services.order_extras`` is untouched, so reviewing a piece of feedback cannot
  change an order's issue state.
"""

from datetime import UTC, datetime
from decimal import Decimal

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.order_status import OrderStatus
from app.models.order import Order
from app.models.order_extras import OrderIssue
from app.models.pilot_feedback import PilotFeedback
from app.models.user import User


def _order_link_or_error(db: Session, user: User, order_id: int) -> None:
    """The linked order must be the caller's own — as buyer or as farmer."""
    order = db.get(Order, order_id)
    if order is None or user.id not in (order.buyer_id, order.farmer_id):
        # 404, like every other record-level check: do not confirm someone else's id.
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Order not found")


def _primary_role(user: User) -> str | None:
    """The role to label the feedback with: the first one the account holds."""
    roles = sorted(r.role for r in user.roles)
    return roles[0] if roles else None


def create_feedback(
    db: Session,
    user: User,
    *,
    message: str,
    screen: str | None,
    order_id: int | None,
) -> PilotFeedback:
    if order_id is not None:
        _order_link_or_error(db, user, order_id)

    entry = PilotFeedback(
        user_id=user.id,
        role=_primary_role(user),
        screen=screen,
        message=message,
        order_id=order_id,
    )
    db.add(entry)
    db.flush()
    return entry


def my_feedback(
    db: Session, user: User, *, limit: int, offset: int
) -> tuple[list[PilotFeedback], int]:
    conditions = [PilotFeedback.user_id == user.id]
    total = db.scalar(select(func.count()).select_from(PilotFeedback).where(*conditions)) or 0
    items = db.scalars(
        select(PilotFeedback)
        .where(*conditions)
        .order_by(PilotFeedback.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return list(items), total


# --- operator: feedback -----------------------------------------------------


def _feedback_conditions(
    review: str, screen: str | None, role: str | None, user_id: int | None
) -> list:
    conditions: list = []
    if review == "unreviewed":
        conditions.append(PilotFeedback.reviewed_at.is_(None))
    elif review == "reviewed":
        conditions.append(PilotFeedback.reviewed_at.is_not(None))
    if screen and screen.strip():
        conditions.append(PilotFeedback.screen == screen.strip())
    if role and role.strip():
        conditions.append(PilotFeedback.role == role.strip())
    if user_id is not None:
        conditions.append(PilotFeedback.user_id == user_id)
    return conditions


def list_feedback_for_support(
    db: Session,
    *,
    review: str,
    screen: str | None,
    role: str | None,
    user_id: int | None,
    limit: int,
    offset: int,
) -> tuple[list[tuple[PilotFeedback, User]], int, int]:
    """Rows joined with their author, newest first, plus totals.

    Unreviewed entries come first so the operator works through the queue; within
    each group the newest is on top.
    """
    conditions = _feedback_conditions(review, screen, role, user_id)
    total = db.scalar(select(func.count()).select_from(PilotFeedback).where(*conditions)) or 0
    unreviewed = db.scalar(
        select(func.count()).select_from(PilotFeedback).where(PilotFeedback.reviewed_at.is_(None))
    ) or 0
    rows = db.execute(
        select(PilotFeedback, User)
        .join(User, User.id == PilotFeedback.user_id)
        .where(*conditions)
        .order_by(PilotFeedback.reviewed_at.is_not(None), PilotFeedback.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return [(row[0], row[1]) for row in rows], total, unreviewed


def mark_reviewed(db: Session, feedback_id: int, operator: User) -> PilotFeedback:
    entry = db.scalars(
        select(PilotFeedback).where(PilotFeedback.id == feedback_id).with_for_update()
    ).first()
    if entry is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Feedback not found")
    if entry.reviewed_at is None:
        entry.reviewed_at = datetime.now(UTC)
        entry.reviewed_by = operator.id
        db.flush()
    return entry


# --- operator: existing order issues (read-only) ----------------------------


def list_issues_for_support(
    db: Session,
    *,
    status_filter: str | None,
    order_id: int | None,
    limit: int,
    offset: int,
) -> tuple[list[OrderIssue], int]:
    """The buyer/farmer issue threads, for review only.

    Deliberately read-only: this desk never responds to or closes an issue — that
    stays with the farmer and the buyer.
    """
    conditions: list = []
    if status_filter and status_filter.strip():
        if status_filter.strip() not in {"open", "responded", "closed"}:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="status must be one of open, responded, closed",
            )
        conditions.append(OrderIssue.status == status_filter.strip())
    if order_id is not None:
        conditions.append(OrderIssue.order_id == order_id)

    total = db.scalar(select(func.count()).select_from(OrderIssue).where(*conditions)) or 0
    items = db.scalars(
        select(OrderIssue)
        .where(*conditions)
        .order_by(OrderIssue.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return list(items), total


def _kg(value: Decimal | None) -> str | None:
    return format(value, "f") if value is not None else None


def issue_row(issue: OrderIssue) -> dict:
    return {
        "id": issue.id,
        "order_id": issue.order_id,
        "buyer_id": issue.buyer_id,
        "farmer_id": issue.farmer_id,
        "category": issue.category,
        "description": issue.description,
        "quantity_short_kg": _kg(issue.quantity_short_kg),
        "status": issue.status,
        "response": issue.response,
        "responded_at": issue.responded_at,
        "closed_at": issue.closed_at,
        "created_at": issue.created_at,
    }


# --- operator dashboard counts ---------------------------------------------


def support_counts(db: Session) -> dict[str, int]:
    """One round trip for the desk header: the queues the operator cares about."""
    unreviewed = db.scalar(
        select(func.count()).select_from(PilotFeedback).where(PilotFeedback.reviewed_at.is_(None))
    ) or 0
    feedback_total = db.scalar(select(func.count()).select_from(PilotFeedback)) or 0
    open_issues = db.scalar(
        select(func.count())
        .select_from(OrderIssue)
        .where(OrderIssue.status != "closed")
    ) or 0
    completed_orders = db.scalar(
        select(func.count())
        .select_from(Order)
        .where(Order.status == OrderStatus.COMPLETED.value)
    ) or 0
    return {
        "unreviewed_feedback": unreviewed,
        "feedback_total": feedback_total,
        "open_issues": open_issues,
        "completed_orders": completed_orders,
    }
