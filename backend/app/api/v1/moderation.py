"""Post reporting and moderation endpoints (Phase 12).

| Method | Path | Who |
| --- | --- | --- |
| `POST` | `/api/v1/posts/{id}/report` | any signed-in reader (published posts) |
| `GET` | `/api/v1/moderation/reports` | moderator (`MODERATOR_USER_IDS`) |
| `GET` | `/api/v1/moderation/reports/{id}` | moderator |
| `POST` | `/api/v1/moderation/reports/{id}/dismiss` | moderator |
| `POST` | `/api/v1/moderation/posts/{id}/hide` | moderator |
| `POST` | `/api/v1/moderation/posts/{id}/restore` | moderator |
| `GET` | `/api/v1/moderation/posts/{id}/history` | moderator |

Hiding is a **moderation** decision, stored in its own column: a reader loses the post
from the feed, search and detail page, and new playback URLs stop being issued, while the
author's draft/publication state is left exactly as it was.
"""

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import CurrentUser, DbSession, Moderator
from app.core.moderation import REPORT_STATUSES, ModerationStatus, ReportStatus
from app.models.moderation import PostReport
from app.models.post import FarmingPost
from app.models.user import User
from app.schemas.moderation import (
    ModerationActionRead,
    ModerationActionWrite,
    ModerationState,
    ReportAccepted,
    ReportCreate,
    ReportedPost,
    ReportPage,
    ReportReview,
)
from app.services import moderation

router = APIRouter(tags=["moderation"])


# --- reader reporting -------------------------------------------------------


@router.post(
    "/posts/{post_id}/report",
    response_model=ReportAccepted,
    status_code=status.HTTP_201_CREATED,
    summary="Report a published post (any signed-in reader; repeated taps are safe)",
    responses={
        200: {"description": "You already have an open report on this post"},
        404: {"description": "Post not found, not published, or hidden"},
        409: {"description": "You cannot report your own post"},
        422: {"description": "Unknown reason or a note that is too long"},
    },
)
def report_post(
    post_id: int,
    payload: ReportCreate,
    current_user: CurrentUser,
    db: DbSession,
    response: Response,
) -> ReportAccepted:
    post = db.get(FarmingPost, post_id)
    if post is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Post not found")
    report, created = moderation.report_post(
        db, post, current_user, reason=payload.reason, note=payload.note
    )
    db.commit()
    db.refresh(report)
    # 201 when this call created the report; a retry answers 200 with the same report,
    # so the client can tell "reported" from "already reported" without an error.
    response.status_code = status.HTTP_201_CREATED if created else status.HTTP_200_OK
    return ReportAccepted(
        report_id=report.id,
        post_id=report.post_id,
        status=report.status,
        reason=report.reason,
        created_at=report.created_at,
        already_reported=not created,
    )


# --- moderator queue --------------------------------------------------------


def _to_review(report: PostReport, post: FarmingPost, open_count: int, reporter) -> ReportReview:
    return ReportReview(
        id=report.id,
        post_id=report.post_id,
        reason=report.reason,
        note=report.note,
        status=report.status,
        created_at=report.created_at,
        reviewed_by=report.reviewed_by,
        reviewed_at=report.reviewed_at,
        reporter_id=reporter.id,
        reporter_name=reporter.name,
        reporter_email=reporter.email,
        post=ReportedPost.model_validate(post),
        open_reports_on_post=open_count,
    )


@router.get(
    "/moderation/reports",
    response_model=ReportPage,
    summary="The moderation queue (configured moderators only)",
    responses={403: {"description": "Not a configured moderator"}},
)
def list_reports(
    moderator: Moderator,
    db: DbSession,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    post_id: Annotated[int | None, Query(gt=0)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ReportPage:
    if status_filter is not None and status_filter not in REPORT_STATUSES:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"status must be one of {sorted(REPORT_STATUSES)}",
        )
    rows, total = moderation.list_reports(
        db, status_filter=status_filter, post_id=post_id, limit=limit, offset=offset
    )
    counts = moderation.open_report_counts(db, sorted({r.post_id for r, _, _ in rows}))
    return ReportPage(
        items=[_to_review(r, p, counts.get(r.post_id, 0), u) for r, p, u in rows],
        total=total,
        limit=limit,
        offset=offset,
        open_count=moderation.count_open_reports(db),
    )


def _report_or_404(db: Session, report_id: int) -> PostReport:
    report = db.get(PostReport, report_id)
    if report is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Report not found")
    return report


@router.get(
    "/moderation/reports/{report_id}",
    response_model=ReportReview,
    summary="One report, with the reporter (moderators only)",
    responses={403: {"description": "Not a configured moderator"}, 404: {"description": "No such report"}},
)
def read_report(report_id: int, moderator: Moderator, db: DbSession) -> ReportReview:
    report = _report_or_404(db, report_id)
    post = db.get(FarmingPost, report.post_id)
    reporter = db.get(User, report.reporter_id)
    counts = moderation.open_report_counts(db, [report.post_id])
    return _to_review(report, post, counts.get(report.post_id, 0), reporter)


@router.post(
    "/moderation/reports/{report_id}/dismiss",
    response_model=ReportReview,
    summary="Dismiss a report without changing the post (idempotent)",
    responses={403: {"description": "Not a configured moderator"}, 404: {"description": "No such report"}},
)
def dismiss_report(report_id: int, moderator: Moderator, db: DbSession) -> ReportReview:
    report = _report_or_404(db, report_id)
    moderation.dismiss_report(db, report, moderator)
    db.commit()
    db.refresh(report)
    post = db.get(FarmingPost, report.post_id)
    reporter = db.get(User, report.reporter_id)
    counts = moderation.open_report_counts(db, [report.post_id])
    return _to_review(report, post, counts.get(report.post_id, 0), reporter)


# --- hide / restore ---------------------------------------------------------


def _state(db: Session, post: FarmingPost, action, changed: bool) -> ModerationState:
    return ModerationState(
        post_id=post.id,
        moderation_status=post.moderation_status,
        changed=changed,
        action=ModerationActionRead.model_validate(action) if action is not None else None,
        open_reports=moderation.open_report_counts(db, [post.id]).get(post.id, 0),
    )


@router.post(
    "/moderation/posts/{post_id}/hide",
    response_model=ModerationState,
    summary="Hide a post from readers (moderators only; idempotent)",
    responses={403: {"description": "Not a configured moderator"}, 404: {"description": "No such post"}},
)
def hide_post(
    post_id: int, payload: ModerationActionWrite, moderator: Moderator, db: DbSession
) -> ModerationState:
    post = moderation.lock_post(db, post_id)
    action, changed = moderation.set_visibility(
        db, post, moderator, hide=True, reason=payload.reason
    )
    db.commit()
    db.refresh(post)
    return _state(db, post, action, changed)


@router.post(
    "/moderation/posts/{post_id}/restore",
    response_model=ModerationState,
    summary="Restore a hidden post (moderators only; idempotent)",
    responses={403: {"description": "Not a configured moderator"}, 404: {"description": "No such post"}},
)
def restore_post(
    post_id: int, payload: ModerationActionWrite, moderator: Moderator, db: DbSession
) -> ModerationState:
    post = moderation.lock_post(db, post_id)
    action, changed = moderation.set_visibility(
        db, post, moderator, hide=False, reason=payload.reason
    )
    db.commit()
    db.refresh(post)
    return _state(db, post, action, changed)


@router.get(
    "/moderation/posts/{post_id}/history",
    response_model=list[ModerationActionRead],
    summary="Audit trail for one post (moderators only)",
    responses={403: {"description": "Not a configured moderator"}, 404: {"description": "No such post"}},
)
def post_history(post_id: int, moderator: Moderator, db: DbSession) -> list[ModerationActionRead]:
    if db.get(FarmingPost, post_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Post not found")
    return [ModerationActionRead.model_validate(a) for a in moderation.moderation_history(db, post_id)]
