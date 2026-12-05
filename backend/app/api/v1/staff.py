"""Staff role management and the staff audit log (internal).

Every route here is gated on a **live database lookup** of ``user_staff_roles``, so revoking
a role takes effect on the revoked account's next request even if its JWT is still valid.

| `GET`  | `/api/v1/staff/me`                      | staff — roles **and effective permissions** now  |
| `POST` | `/api/v1/staff/admins/{user_id}`        | Super Admin — grant the Admin role              |
| `DELETE`| `/api/v1/staff/admins/{user_id}`       | Super Admin — revoke the Admin role             |
| `POST` | `/api/v1/staff/permissions/{permission}/{user_id}` | Super Admin — grant support or moderation |
| `DELETE`| `/api/v1/staff/permissions/{permission}/{user_id}`| Super Admin — revoke it                  |
| `GET`  | `/api/v1/staff/audit`                   | Super Admin — role **and permission** audit log |

A repeated identical request is a no-op (``changed: false``) and writes no second audit
event. ``super_admin`` is not assignable here: it is created only by the bootstrap CLI, so
there is no API path that mints a second one or escalates an Admin.
"""

from typing import Annotated

from fastapi import APIRouter, Query
from sqlalchemy import select

from app.api.deps import DbSession, StaffUser, SuperAdminUser
from app.core.staff import StaffAction, StaffPermission, StaffRole
from app.models.user import User
from app.schemas.staff import (
    StaffAuditPage,
    StaffAuditRead,
    StaffPermissionRead,
    StaffRoleRead,
    StaffRolesRead,
)
from app.services import staff as service
from app.services.staff import StaffChange

router = APIRouter(prefix="/staff", tags=["staff"])


@router.get(
    "/me",
    response_model=StaffRolesRead,
    summary="The staff roles your account holds right now (staff)",
    responses={403: {"description": "Account holds no staff role"}},
)
def my_staff_roles(current_user: StaffUser, db: DbSession) -> StaffRolesRead:
    """Read from the database on every call, so this is never stale relative to a revoke."""
    roles = service.staff_roles(db, current_user.id)
    return StaffRolesRead(
        user_id=current_user.id,
        roles=sorted(roles, key=lambda r: r.value),
        is_staff=bool(roles),
        is_super_admin=StaffRole.SUPER_ADMIN in roles,
        permissions=sorted(service.effective_permissions(db, current_user.id), key=lambda p: p.value),
    )


@router.post(
    "/admins/{user_id}",
    response_model=StaffRoleRead,
    summary="Grant the Admin role to an existing user (Super Admin)",
    responses={
        200: {"description": "Already an Admin — no change, no new audit event"},
        403: {"description": "Account is not a Super Admin"},
        404: {"description": "No such user"},
        409: {"description": "A concurrent request applied the same change"},
    },
)
def grant_admin(
    user_id: int, current_user: SuperAdminUser, db: DbSession
) -> StaffRoleRead:
    change = service.grant_role(
        db, actor=current_user, target_user_id=user_id, role=StaffRole.ADMIN
    )
    return StaffRoleRead(
        user_id=change.user_id,
        role=StaffRole(change.role),
        action=change.action,
        changed=change.changed,
    )


@router.delete(
    "/admins/{user_id}",
    response_model=StaffRoleRead,
    summary="Revoke the Admin role from a user (Super Admin)",
    responses={
        200: {"description": "Not an Admin — no change, no new audit event"},
        403: {"description": "Account is not a Super Admin"},
        404: {"description": "No such user"},
        409: {"description": "A concurrent request applied the same change"},
    },
)
def revoke_admin(
    user_id: int, current_user: SuperAdminUser, db: DbSession
) -> StaffRoleRead:
    change = service.revoke_role(
        db, actor=current_user, target_user_id=user_id, role=StaffRole.ADMIN
    )
    return StaffRoleRead(
        user_id=change.user_id,
        role=StaffRole(change.role),
        action=change.action,
        changed=change.changed,
    )


# --- permissions (support / moderation) --------------------------------------
#
# Separate from the Admin role on purpose: an Admin may handle support tickets without
# being able to remove posts, and a moderator may remove posts without reading any
# user's feedback. Both are audited exactly like role changes.


def _permission_result(change: StaffChange) -> StaffPermissionRead:
    return StaffPermissionRead(
        user_id=change.user_id,
        permission=StaffPermission(change.role),
        action=change.action,
        changed=change.changed,
    )


@router.post(
    "/permissions/{permission}/{user_id}",
    response_model=StaffPermissionRead,
    summary="Grant support or moderation to an existing user (Super Admin)",
    responses={
        200: {"description": "Already held — no change, no new audit event"},
        403: {"description": "Account is not a Super Admin"},
        404: {"description": "No such user"},
        409: {"description": "A concurrent request applied the same change"},
        422: {"description": "Unknown permission"},
    },
)
def grant_permission(
    permission: StaffPermission, user_id: int, current_user: SuperAdminUser, db: DbSession
) -> StaffPermissionRead:
    change = service.grant_permission(
        db, actor=current_user, target_user_id=user_id, permission=permission
    )
    return _permission_result(change)


@router.delete(
    "/permissions/{permission}/{user_id}",
    response_model=StaffPermissionRead,
    summary="Revoke support or moderation from a user (Super Admin)",
    responses={
        200: {"description": "Not held — no change, no new audit event"},
        403: {"description": "Account is not a Super Admin"},
        404: {"description": "No such user"},
        409: {"description": "A concurrent request applied the same change"},
        422: {"description": "Unknown permission"},
    },
)
def revoke_permission(
    permission: StaffPermission, user_id: int, current_user: SuperAdminUser, db: DbSession
) -> StaffPermissionRead:
    change = service.revoke_permission(
        db, actor=current_user, target_user_id=user_id, permission=permission
    )
    return _permission_result(change)


@router.get(
    "/audit",
    response_model=StaffAuditPage,
    summary="Staff role audit log, newest first (Super Admin)",
    responses={403: {"description": "Account is not a Super Admin"}},
)
def audit_log(
    current_user: SuperAdminUser,
    db: DbSession,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> StaffAuditPage:
    items, total = service.list_audit_events(db, limit=limit, offset=offset)
    # One query for the names on this page, rather than two per row.
    ids = {e.actor_id for e in items if e.actor_id is not None} | {
        e.target_user_id for e in items
    }
    names = (
        {
            uid: name
            for uid, name in db.execute(
                select(User.id, User.name).where(User.id.in_(ids))
            ).all()
        }
        if ids
        else {}
    )
    return StaffAuditPage(
        items=[
            StaffAuditRead(
                id=e.id,
                actor_id=e.actor_id,
                actor_name=names.get(e.actor_id) if e.actor_id is not None else None,
                actor_source=e.actor_source,
                target_user_id=e.target_user_id,
                target_name=names.get(e.target_user_id),
                # A role name or a permission name; both are plain strings in the log.
                role=e.role,
                action=StaffAction(e.action),
                action_seq=e.action_seq,
                created_at=e.created_at,
            )
            for e in items
        ],
        total=total,
        limit=limit,
        offset=offset,
    )


# Audit rows are append-only: there is deliberately no update or delete route.
