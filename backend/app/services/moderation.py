"""Post reporting and moderation (Phase 12).

Access
------
* **Any signed-in reader** may report a *published* post. Reporting your own post is a
  ``409`` (use the editor instead of the moderation queue).
* **Only configured moderators** (``MODERATOR_USER_IDS``) may list reports, dismiss
  them, hide a post or restore it. Reporter identities are returned **only** from these
  moderator endpoints; a reader never sees who else reported.
* A reader who has already reported a post sees a confirmation, not an error — the
  partial unique index on ``(post_id, reporter_id) WHERE status = 'open'`` decides.

Concurrency
-----------
A report insert that loses the unique race rolls back to its savepoint and returns the
report that won (``created=False``). Hide/restore lock the **post row**
(``SELECT ... FOR UPDATE``) so two moderators cannot apply contradictory actions in one
transaction, and each action appends its audit row with the resulting status.
"""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.moderation import (
    MODERATION_REASON_MAX_LENGTH,
    ModerationStatus,
    ReportReason,
    ReportStatus,
)
from app.core.post_status import PostStatus
from app.models.moderation import PostModerationAction, PostReport
from app.models.post import FarmingPost
from app.models.user import User
from app.services.notifications import notify_post_moderated


def _not_found(detail: str = "Post not found") -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, detail=detail)


def _conflict(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, detail=detail)


def is_reader_visible(post: FarmingPost) -> bool:
    """Published **and** not hidden: the only posts a reader may open or play."""
    return (
        post.status == PostStatus.PUBLISHED.value
        and post.moderation_status == ModerationStatus.VISIBLE.value
    )


# --- reporting --------------------------------------------------------------


def report_post(
    db: Session,
    post: FarmingPost,
    reporter: User,
    *,
    reason: ReportReason,
    note: str | None,
) -> tuple[PostReport, bool]:
    """Create one open report per reader per post. Returns ``(report, created)``."""
    if post.status != PostStatus.PUBLISHED.value:
        raise _not_found()
    if post.moderation_status == ModerationStatus.HIDDEN.value:
        raise _not_found()
    if post.author_id == reporter.id:
        raise _conflict("You cannot report your own post")

    existing = db.scalars(
        select(PostReport).where(
            PostReport.post_id == post.id,
            PostReport.reporter_id == reporter.id,
            PostReport.status == ReportStatus.OPEN.value,
        )
    ).first()
    if existing is not None:
        return existing, False  # a retry, or a second tap: show the same confirmation

    report = PostReport(
        post_id=post.id,
        reporter_id=reporter.id,
        reason=reason.value,
        note=note,
        status=ReportStatus.OPEN.value,
    )
    db.add(report)
    try:
        db.flush()
    except IntegrityError:
        # Another tab won the one-open-report index; resolve to it.
        db.rollback()
        won = db.scalars(
            select(PostReport).where(
                PostReport.post_id == post.id,
                PostReport.reporter_id == reporter.id,
                PostReport.status == ReportStatus.OPEN.value,
            )
        ).first()
        if won is None:  # pragma: no cover - deleted between the two statements
            raise
        return won, False
    return report, True


def open_report_counts(db: Session, post_ids: list[int]) -> dict[int, int]:
    if not post_ids:
        return {}
    rows = db.execute(
        select(PostReport.post_id, func.count())
        .where(PostReport.post_id.in_(post_ids), PostReport.status == ReportStatus.OPEN.value)
        .group_by(PostReport.post_id)
    ).all()
    return {post_id: count for post_id, count in rows}


# --- moderator queue --------------------------------------------------------


def list_reports(
    db: Session,
    *,
    status_filter: str | None,
    post_id: int | None,
    limit: int,
    offset: int,
) -> tuple[list[tuple[PostReport, FarmingPost, User]], int]:
    """Reports with their post and reporter, newest first (moderators only)."""
    conditions = []
    if status_filter:
        conditions.append(PostReport.status == status_filter)
    if post_id:
        conditions.append(PostReport.post_id == post_id)

    total = db.scalar(select(func.count()).select_from(PostReport).where(*conditions)) or 0
    rows = db.execute(
        select(PostReport, FarmingPost, User)
        .join(FarmingPost, FarmingPost.id == PostReport.post_id)
        .join(User, User.id == PostReport.reporter_id)
        .where(*conditions)
        # Open reports first, then newest.
        .order_by(
            (PostReport.status != ReportStatus.OPEN.value),
            PostReport.id.desc(),
        )
        .limit(limit)
        .offset(offset)
    ).all()
    return [(r, p, u) for r, p, u in rows], total


def count_open_reports(db: Session) -> int:
    return db.scalar(
        select(func.count())
        .select_from(PostReport)
        .where(PostReport.status == ReportStatus.OPEN.value)
    ) or 0


def dismiss_report(db: Session, report: PostReport, moderator: User) -> tuple[PostReport, bool]:
    """Close an open report without changing the post. Idempotent."""
    if report.status != ReportStatus.OPEN.value:
        return report, False
    report.status = ReportStatus.DISMISSED.value
    report.reviewed_by = moderator.id
    report.reviewed_at = datetime.now(UTC)
    db.flush()
    return report, True


# --- hide / restore ---------------------------------------------------------


def lock_post(db: Session, post_id: int) -> FarmingPost:
    post = db.scalars(
        select(FarmingPost).where(FarmingPost.id == post_id).with_for_update()
    ).first()
    if post is None:
        raise _not_found()
    return post


def set_visibility(
    db: Session,
    post: FarmingPost,
    moderator: User,
    *,
    hide: bool,
    reason: str | None,
) -> tuple[PostModerationAction | None, bool]:
    """Hide or restore a post. Returns ``(action, changed)``; no-op when unchanged.

    Hiding closes every open report on the post as ``actioned`` (with this moderator and
    time), which is what removes them from the queue. The post's own ``status`` is never
    touched: a hidden post stays ``published`` in the author's editor, so the author can
    see that the moderation decision — not their own draft state — is why it is gone.
    Restoring simply flips the visibility flag back.
    """
    target = ModerationStatus.HIDDEN if hide else ModerationStatus.VISIBLE
    if post.moderation_status == target.value:
        return None, False

    if reason is not None:
        reason = reason.strip() or None
    if reason is not None and len(reason) > MODERATION_REASON_MAX_LENGTH:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"A moderation reason may be at most {MODERATION_REASON_MAX_LENGTH} characters",
        )

    post.moderation_status = target.value
    action = PostModerationAction(
        post_id=post.id,
        moderator_id=moderator.id,
        action="hide" if hide else "restore",
        resulting_status=target.value,
        reason=reason,
    )
    db.add(action)
    db.flush()

    if hide:
        now = datetime.now(UTC)
        for report in db.scalars(
            select(PostReport).where(
                PostReport.post_id == post.id,
                PostReport.status == ReportStatus.OPEN.value,
            )
        ):
            report.status = ReportStatus.ACTIONED.value
            report.reviewed_by = moderator.id
            report.reviewed_at = now

    notify_post_moderated(
        db,
        post_id=post.id,
        author_id=post.author_id,
        action_id=action.id,
        action=action.action,
        reason=reason,
    )
    db.flush()
    return action, True


def moderation_history(db: Session, post_id: int) -> list[PostModerationAction]:
    return list(
        db.scalars(
            select(PostModerationAction)
            .where(PostModerationAction.post_id == post_id)
            .order_by(PostModerationAction.id)
        ).all()
    )
