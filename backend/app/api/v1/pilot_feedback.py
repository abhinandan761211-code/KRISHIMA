"""Pilot feedback and the operator support desk (Phase 9).

Access is split in two:

* ``/feedback/*`` — any signed-in account, scoped to its own submissions.
* ``/support/*`` — the **support permission**, held in ``user_staff_permissions`` and read
  on every request (``SupportOperator`` in ``app.api.deps``). A Super Admin holds it
  implicitly. An ordinary account gets ``403``; there is no route that exposes another
  user's feedback to anyone else. ``SUPPORT_OPERATOR_IDS`` is still honoured as a
  compatibility source while existing operators are migrated onto the permission.

The same permission gates the payment reconciliation report
(``/support/payments/reconciliation``), so an account that may read feedback may also
open Payment Review — and one that may not, may not.

The support desk is read-only with respect to order issues. The buyer→farmer→close
flow is untouched; reviewing feedback only sets ``reviewed_at`` / ``reviewed_by``.
"""

from typing import Annotated

from fastapi import APIRouter, Query, status

from app.api.deps import CurrentUser, DbSession, SupportOperator
from app.schemas.payment import ReviewPage, ReviewRow
from app.schemas.pilot_feedback import (
    FeedbackCreate,
    FeedbackPage,
    FeedbackRead,
    FeedbackReviewFilter,
    FeedbackSupportRead,
    ReviewResult,
    SupportFeedbackPage,
    SupportIssuePage,
    SupportIssueRead,
)
from app.services import pilot_feedback as service

router = APIRouter(tags=["pilot support"])


# --- any signed-in account ---------------------------------------------------


@router.post(
    "/feedback",
    response_model=FeedbackRead,
    status_code=status.HTTP_201_CREATED,
    summary="Send feedback about the pilot (any signed-in account)",
    responses={
        404: {"description": "order_id is not one of the caller's own orders"},
        422: {"description": "Message too short, or invalid order id"},
    },
)
def submit_feedback(payload: FeedbackCreate, current_user: CurrentUser, db: DbSession) -> FeedbackRead:
    entry = service.create_feedback(
        db,
        current_user,
        message=payload.message,
        screen=payload.screen,
        order_id=payload.order_id,
    )
    db.commit()
    db.refresh(entry)
    return FeedbackRead.model_validate(entry)


@router.get(
    "/feedback/mine",
    response_model=FeedbackPage,
    summary="The caller's own feedback, newest first",
)
def my_feedback(
    current_user: CurrentUser,
    db: DbSession,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> FeedbackPage:
    items, total = service.my_feedback(db, current_user, limit=limit, offset=offset)
    return FeedbackPage(
        items=[FeedbackRead.model_validate(i) for i in items],
        total=total,
        limit=limit,
        offset=offset,
    )


# --- pilot operator ----------------------------------------------------------


@router.get(
    "/support/feedback",
    response_model=SupportFeedbackPage,
    summary="Review pilot feedback (configured operator only)",
    responses={403: {"description": "Not a configured support operator"}},
)
def support_feedback(
    operator: SupportOperator,
    db: DbSession,
    review: Annotated[FeedbackReviewFilter, Query()] = "all",
    screen: Annotated[str | None, Query(max_length=120)] = None,
    role: Annotated[str | None, Query(max_length=32)] = None,
    user_id: Annotated[int | None, Query(gt=0)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> SupportFeedbackPage:
    rows, total, unreviewed = service.list_feedback_for_support(
        db,
        review=review,
        screen=screen,
        role=role,
        user_id=user_id,
        limit=limit,
        offset=offset,
    )
    items = [
        FeedbackSupportRead(
            id=entry.id,
            role=entry.role,
            screen=entry.screen,
            message=entry.message,
            order_id=entry.order_id,
            created_at=entry.created_at,
            user_id=author.id,
            user_name=author.name,
            user_email=author.email,
            reviewed_at=entry.reviewed_at,
            reviewed_by=entry.reviewed_by,
        )
        for entry, author in rows
    ]
    return SupportFeedbackPage(
        items=items, total=total, unreviewed=unreviewed, limit=limit, offset=offset
    )


@router.post(
    "/support/feedback/{feedback_id}/review",
    response_model=ReviewResult,
    summary="Mark feedback reviewed (operator only; idempotent)",
    responses={
        403: {"description": "Not a configured support operator"},
        404: {"description": "Feedback not found"},
    },
)
def review_feedback(feedback_id: int, operator: SupportOperator, db: DbSession) -> ReviewResult:
    entry = service.mark_reviewed(db, feedback_id, operator)
    db.commit()
    db.refresh(entry)
    return ReviewResult(
        id=entry.id, reviewed_at=entry.reviewed_at, reviewed_by=entry.reviewed_by
    )


@router.get(
    "/support/issues",
    response_model=SupportIssuePage,
    summary="Existing buyer issues, for review only (operator only)",
    responses={
        403: {"description": "Not a configured support operator"},
        422: {"description": "status must be open, responded or closed"},
    },
)
def support_issues(
    operator: SupportOperator,
    db: DbSession,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    order_id: Annotated[int | None, Query(gt=0)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> SupportIssuePage:
    items, total = service.list_issues_for_support(
        db, status_filter=status_filter, order_id=order_id, limit=limit, offset=offset
    )
    return SupportIssuePage(
        items=[SupportIssueRead(**service.issue_row(i)) for i in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/support/counts",
    summary="Queue sizes for the support desk header (operator only)",
    responses={403: {"description": "Not a configured support operator"}},
)
def support_counts(operator: SupportOperator, db: DbSession) -> dict[str, int]:
    return service.support_counts(db)


@router.get(
    "/support/payments/reconciliation",
    response_model=ReviewPage,
    summary="Payment records that need a human (operator only, read-only)",
    responses={403: {"description": "Not a configured support operator"}},
)
def payment_reconciliation(operator: SupportOperator, db: DbSession) -> ReviewPage:
    """Phase 10 rows whose delivery charge was still pending when money was recorded.

    Nothing is rewritten: the report lists the orders so the operator can reconcile the
    real amount with the buyer and farmer. Rows written from Phase 11 onwards cannot land
    here, because a payment submission now requires a known total.
    """
    from app.schemas.payment import ReviewPage, ReviewRow
    from app.services.payments import payments_needing_reconciliation

    rows = payments_needing_reconciliation(db)
    return ReviewPage(count=len(rows), items=[ReviewRow(**r) for r in rows])
