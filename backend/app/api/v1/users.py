"""Authenticated user endpoints."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import select

from app.api.deps import (
    CurrentUser,
    DbSession,
    is_moderator,
    is_support_operator,
    require_any_role,
)
from app.core.roles import Role
from app.models.user import User, UserRole
from app.schemas.auth import UserRead

router = APIRouter(prefix="/users", tags=["users"])


class AccountSummary(BaseModel):
    """Name + id of another account, for pickers. Never includes email or password."""

    id: int
    name: str


@router.get(
    "/me",
    response_model=UserRead,
    summary="Return the authenticated user's profile and roles",
    responses={401: {"description": "Missing or invalid bearer token"}},
)
def read_me(current_user: CurrentUser, db: DbSession) -> UserRead:
    # Both flags are resolved from the database on every call, so they reflect a
    # revocation immediately rather than whatever the token said at login.
    return UserRead.from_user(
        current_user,
        support_operator=is_support_operator(current_user, db),
        moderator=is_moderator(current_user, db),
    )


@router.get(
    "/accounts",
    response_model=list[AccountSummary],
    summary="List accounts holding a given role (farmers choose a transporter by name)",
    responses={403: {"description": "Account lacks a farmer or warehouse_operator role"}},
)
def list_accounts(
    db: DbSession,
    role: Annotated[Role, Query(description="Role the listed accounts must hold")],
    current_user: Annotated[User, Depends(require_any_role(Role.FARMER, Role.WAREHOUSE_OPERATOR))],
    q: Annotated[str | None, Query(max_length=120, description="Name filter")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> list[AccountSummary]:
    conditions = [UserRole.role == role.value, User.id != current_user.id]
    if q and q.strip():
        conditions.append(User.name.ilike(f"%{q.strip()}%"))
    rows = db.execute(
        select(User.id, User.name)
        .join(UserRole, UserRole.user_id == User.id)
        .where(*conditions)
        .order_by(User.name)
        .limit(limit)
    ).all()
    return [AccountSummary(id=row.id, name=row.name) for row in rows]
