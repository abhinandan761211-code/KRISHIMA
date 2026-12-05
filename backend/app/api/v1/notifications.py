"""In-app notification endpoints (Phase 7A).

Every route is scoped to ``current_user.id`` in the query itself; a notification
belonging to someone else answers **404**, exactly like orders and shipments, so
an id never reveals that another account's notification exists.

Order/shipment notifications are written by the order and shipment services in
the same transaction as the state change (see ``app.services.notifications``).
"""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import func, select, update

from app.api.deps import CurrentUser, DbSession
from app.models.notification import Notification
from app.schemas.notification import (
    MarkAllReadResult,
    MarkReadResult,
    NotificationPage,
    NotificationRead,
    UnreadCount,
)

router = APIRouter(tags=["notifications"])


def _unread_count(db: DbSession, user_id: int) -> int:
    return (
        db.scalar(
            select(func.count())
            .select_from(Notification)
            .where(Notification.user_id == user_id, Notification.read_at.is_(None))
        )
        or 0
    )


@router.get(
    "/notifications",
    response_model=NotificationPage,
    summary="List the caller's notifications, newest first",
)
def list_notifications(
    current_user: CurrentUser,
    db: DbSession,
    unread_only: Annotated[bool, Query()] = False,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> NotificationPage:
    conditions = [Notification.user_id == current_user.id]
    if unread_only:
        conditions.append(Notification.read_at.is_(None))
    total = db.scalar(select(func.count()).select_from(Notification).where(*conditions)) or 0
    items = db.scalars(
        select(Notification)
        .where(*conditions)
        .order_by(Notification.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return NotificationPage(
        items=[NotificationRead.model_validate(n) for n in items],
        total=total,
        unread=_unread_count(db, current_user.id),
        limit=limit,
        offset=offset,
    )


@router.get(
    "/notifications/unread-count",
    response_model=UnreadCount,
    summary="Unread notification count for the caller",
)
def unread_count(current_user: CurrentUser, db: DbSession) -> UnreadCount:
    return UnreadCount(unread=_unread_count(db, current_user.id))


@router.get(
    "/notifications/{notification_id}",
    response_model=NotificationRead,
    summary="Read one of the caller's notifications",
    responses={404: {"description": "Not found, or not the caller's notification"}},
)
def read_notification(notification_id: int, current_user: CurrentUser, db: DbSession) -> NotificationRead:
    notification = db.scalars(
        select(Notification).where(
            Notification.id == notification_id, Notification.user_id == current_user.id
        )
    ).first()
    if notification is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Notification not found")
    return NotificationRead.model_validate(notification)


@router.post(
    "/notifications/{notification_id}/read",
    response_model=MarkReadResult,
    summary="Mark one of the caller's notifications read (idempotent)",
    responses={404: {"description": "Not found, or not the caller's notification"}},
)
def mark_read(notification_id: int, current_user: CurrentUser, db: DbSession) -> MarkReadResult:
    notification = db.scalars(
        select(Notification)
        .where(Notification.id == notification_id, Notification.user_id == current_user.id)
        .with_for_update()
    ).first()
    if notification is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Notification not found")
    if notification.read_at is None:
        notification.read_at = datetime.now(UTC)
        db.commit()
    return MarkReadResult(id=notification.id, read_at=notification.read_at)


@router.post(
    "/notifications/read-all",
    response_model=MarkAllReadResult,
    summary="Mark all of the caller's notifications read",
)
def mark_all_read(current_user: CurrentUser, db: DbSession) -> MarkAllReadResult:
    result = db.execute(
        update(Notification)
        .where(Notification.user_id == current_user.id, Notification.read_at.is_(None))
        .values(read_at=datetime.now(UTC))
    )
    db.commit()
    return MarkAllReadResult(marked=result.rowcount or 0)
