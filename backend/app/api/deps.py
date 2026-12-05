"""Reusable FastAPI dependencies: authentication and role checks."""

from collections.abc import Callable, Coroutine
from typing import Annotated, Any

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.roles import Role
from app.core.security import decode_access_token
from app.core.staff import StaffPermission
from app.db.session import get_db
from app.models.user import User
from app.services import staff

bearer_scheme = HTTPBearer(auto_error=False, description="JWT access token from /auth/login")

DbSession = Annotated[Session, Depends(get_db)]

_CREDENTIALS_EXCEPTION = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED,
    detail="Could not validate credentials",
    headers={"WWW-Authenticate": "Bearer"},
)


def get_current_user(
    db: DbSession,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
) -> User:
    if credentials is None or not credentials.credentials:
        raise _CREDENTIALS_EXCEPTION
    try:
        payload = decode_access_token(credentials.credentials)
        user_id = int(payload["sub"])
    except (jwt.PyJWTError, KeyError, TypeError, ValueError):
        raise _CREDENTIALS_EXCEPTION from None

    user = db.get(User, user_id)
    if user is None:
        raise _CREDENTIALS_EXCEPTION
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def require_roles(*required: Role) -> Callable[[User], Coroutine[Any, Any, User]]:
    """Build a dependency that requires the current user to hold *all* given roles."""
    if not required:
        raise ValueError("require_roles() needs at least one role")

    async def dependency(current_user: CurrentUser) -> User:
        held = {Role(r.role) for r in current_user.roles}
        missing = [r.value for r in required if r not in held]
        if missing:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Missing required role(s): {', '.join(missing)}",
            )
        return current_user

    return dependency


def require_any_role(*allowed: Role) -> Callable[[User], Coroutine[Any, Any, User]]:
    """Build a dependency that requires the current user to hold *any* given role.

    Use this when several roles are equally entitled to an action, e.g. a buyer
    or a retailer searching the marketplace.
    """
    if not allowed:
        raise ValueError("require_any_role() needs at least one role")

    async def dependency(current_user: CurrentUser) -> User:
        held = {Role(r.role) for r in current_user.roles}
        if not held.intersection(allowed):
            names = ", ".join(r.value for r in allowed)
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Requires one of the following role(s): {names}",
            )
        return current_user

    return dependency


# --- pilot support (Phase 9) -------------------------------------------------
#
# **Source of access is the database.** A permission is granted in
# ``user_staff_permissions`` and read on every request, so a revoke blocks the next call
# even with an already-issued JWT. Super Admins hold every permission implicitly.
#
# ``SUPPORT_OPERATOR_IDS`` / ``MODERATOR_USER_IDS`` stay honoured as a *compatibility*
# source so accounts already listed keep working after the upgrade. Move them onto a
# permission first (see ``docs/staff-permissions.md``), then drop them from the
# environment. They are the only place an id grants access without a database row.


def _from_allowlist(user_id: int, configured: frozenset[int]) -> bool:
    return user_id in configured


def has_support(db: Session, user_id: int) -> bool:
    """May this account open the support desk and payment review, right now?"""
    return StaffPermission.SUPPORT in staff.effective_permissions(db, user_id) or _from_allowlist(
        user_id, settings.support_operator_id_set
    )


def has_moderation(db: Session, user_id: int) -> bool:
    """May this account moderate posts, right now?"""
    return StaffPermission.MODERATION in staff.effective_permissions(
        db, user_id
    ) or _from_allowlist(user_id, settings.moderator_id_set)


def is_support_operator(user: User, db: Session) -> bool:
    """The ``support.is_operator`` flag shown on ``/users/me``."""
    return has_support(db, user.id)


def require_support_operator(current_user: CurrentUser, db: DbSession) -> User:
    """Allow support permission holders only (an unauthenticated caller gets **401**).

    Applies to the Support Desk **and** the payment reconciliation report.
    """
    if not has_support(db, current_user.id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Pilot support access requires the support permission",
        )
    return current_user


SupportOperator = Annotated[User, Depends(require_support_operator)]


def is_moderator(user: User, db: Session) -> bool:
    """The ``support.is_moderator`` flag shown on ``/users/me``."""
    return has_moderation(db, user.id)


def require_moderator(current_user: CurrentUser, db: DbSession) -> User:
    """Allow moderation permission holders only (everyone else: 403)."""
    if not has_moderation(db, current_user.id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Moderation requires the moderation permission",
        )
    return current_user


Moderator = Annotated[User, Depends(require_moderator)]


# --- staff roles (Admin / Super Admin) ---------------------------------------
#
# Resolved from ``user_staff_roles`` **per request**, never from the JWT. A token stays
# valid after the role is revoked, so trusting a claim inside it would keep granting
# access until the token expired. Reading the table here means the next request is
# refused, which is the behaviour revocation has to have.


def require_staff(current_user: CurrentUser, db: DbSession) -> User:
    """Any staff role (Admin or Super Admin)."""
    if not staff.is_staff(db, current_user.id):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            detail="This action is restricted to staff accounts",
        )
    return current_user


def require_super_admin(current_user: CurrentUser, db: DbSession) -> User:
    """The Super Admin role only."""
    if not staff.is_super_admin(db, current_user.id):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            detail="This action is restricted to Super Admins",
        )
    return current_user


StaffUser = Annotated[User, Depends(require_staff)]
SuperAdminUser = Annotated[User, Depends(require_super_admin)]
