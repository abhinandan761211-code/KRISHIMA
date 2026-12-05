"""Staff role grants and the audit log (internal).

Rules this module is responsible for:

* **Staff access is read from the database, never from the token.** :func:`staff_roles`
  is called by the request dependency on every request, so revoking the Admin role takes
  effect on the next request even while the revoked account's JWT is still valid.
* **The role change and its audit event commit together.** Both happen in one session and
  one ``commit()``; if the audit insert fails the grant/revoke is rolled back with it.
* **A repeated identical request is a no-op.** Granting a role already held (or revoking
  one not held) returns ``changed=False`` and writes nothing, and the audit row's
  ``action_seq`` is computed inside the same transaction so two concurrent retries cannot
  both append an event.
"""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.staff import (
    ALL_STAFF_PERMISSIONS,
    API_ASSIGNABLE_STAFF_ROLES,
    StaffAction,
    StaffPermission,
    StaffRole,
)
from app.models.staff import StaffRoleAudit, UserStaffPermission, UserStaffRole
from app.models.user import User


@dataclass(frozen=True)
class StaffChange:
    """Outcome of a grant/revoke.

    ``changed`` is False for an idempotent repeat, which is what lets the endpoint answer
    200 without a second audit event.
    """

    user_id: int
    role: StaffRole | StaffPermission
    action: StaffAction
    changed: bool


def staff_roles(db: Session, user_id: int) -> set[StaffRole]:
    """The staff roles this account holds **right now**, straight from the database.

    Deliberately not cached and not read from the JWT: that is what makes revocation
    immediate for an already-issued token.
    """
    rows = db.scalars(
        select(UserStaffRole.role).where(UserStaffRole.user_id == user_id)
    ).all()
    return {StaffRole(r) for r in rows}


def is_staff(db: Session, user_id: int) -> bool:
    return bool(staff_roles(db, user_id))


def is_super_admin(db: Session, user_id: int) -> bool:
    return StaffRole.SUPER_ADMIN in staff_roles(db, user_id)


def _get_user_or_404(db: Session, user_id: int) -> User:
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="User not found")
    return user


def _next_action_seq(
    db: Session, target_user_id: int, subject: StaffRole | StaffPermission, action: StaffAction
) -> int:
    """The n-th event of this kind for this target, inside the caller's transaction."""
    highest = db.scalar(
        select(func.max(StaffRoleAudit.action_seq)).where(
            StaffRoleAudit.target_user_id == target_user_id,
            StaffRoleAudit.role == subject.value,
            StaffRoleAudit.action == action.value,
        )
    )
    return int(highest or 0) + 1


def _record(
    db: Session,
    *,
    actor_id: int | None,
    target_user_id: int,
    role: StaffRole | StaffPermission,
    action: StaffAction,
    actor_source: str,
) -> None:
    """Append one audit row, without committing (the caller owns the transaction)."""
    db.add(
        StaffRoleAudit(
            actor_id=actor_id,
            target_user_id=target_user_id,
            role=role.value,
            action=action.value,
            action_seq=_next_action_seq(db, target_user_id, role, action),
            actor_source=actor_source,
        )
    )


def _commit_or_conflict(db: Session) -> None:
    """Commit, turning a lost idempotency race into a clean conflict.

    Two identical requests can both pass the "already held?" check; the unique constraint
    on ``(user_id, role)`` (grant) or the audit event key (revoke) lets only one through.
    The loser rolls back and reports the repeat, so the end state is still exactly one
    role row and one audit event.
    """
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail="That staff role change was already applied by a concurrent request",
        ) from None


def _assert_api_assignable(role: StaffRole) -> None:
    """Refuse ``super_admin`` here, not just at the route.

    The bootstrap path writes its own row, so this guard costs nothing there. Keeping it
    in the service means a future endpoint cannot accidentally expose the top role.
    """
    if role not in API_ASSIGNABLE_STAFF_ROLES:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                f"{role.value!r} cannot be granted or revoked through the API; "
                "it is created only by the bootstrap command"
            ),
        )


def grant_role(
    db: Session,
    *,
    actor: User | None,
    target_user_id: int,
    role: StaffRole,
    actor_source: str = "api",
) -> StaffChange:
    """Give an existing user a staff role. Idempotent: holding it already is a no-op."""
    _assert_api_assignable(role)
    _get_user_or_404(db, target_user_id)

    already = db.scalar(
        select(UserStaffRole.id).where(
            UserStaffRole.user_id == target_user_id, UserStaffRole.role == role.value
        )
    )
    if already is not None:
        return StaffChange(target_user_id, role, StaffAction.GRANT, changed=False)

    db.add(
        UserStaffRole(
            user_id=target_user_id,
            role=role.value,
            granted_by=actor.id if actor is not None else None,
        )
    )
    _record(
        db,
        actor_id=actor.id if actor is not None else None,
        target_user_id=target_user_id,
        role=role,
        action=StaffAction.GRANT,
        actor_source=actor_source,
    )
    _commit_or_conflict(db)
    return StaffChange(target_user_id, role, StaffAction.GRANT, changed=True)


def revoke_role(
    db: Session,
    *,
    actor: User | None,
    target_user_id: int,
    role: StaffRole,
    actor_source: str = "api",
) -> StaffChange:
    """Remove a staff role. Idempotent: not holding it is a no-op."""
    _assert_api_assignable(role)
    _get_user_or_404(db, target_user_id)

    held = db.scalars(
        select(UserStaffRole).where(
            UserStaffRole.user_id == target_user_id, UserStaffRole.role == role.value
        )
    ).first()
    if held is None:
        return StaffChange(target_user_id, role, StaffAction.REVOKE, changed=False)

    db.delete(held)
    _record(
        db,
        actor_id=actor.id if actor is not None else None,
        target_user_id=target_user_id,
        role=role,
        action=StaffAction.REVOKE,
        actor_source=actor_source,
    )
    _commit_or_conflict(db)
    return StaffChange(target_user_id, role, StaffAction.REVOKE, changed=True)


# --- bootstrap (CLI) ---------------------------------------------------------


def bootstrap_super_admin(db: Session, *, email: str) -> StaffChange:
    """Make an **existing** account the first Super Admin.

    Only creates the staff row and the audit event; it does not create accounts or
    passwords, so bootstrapping never introduces a credential nobody chose. Refuses to
    run once a Super Admin exists, so it cannot be used to quietly add a second one.
    """
    existing_super = db.scalar(
        select(UserStaffRole.id).where(UserStaffRole.role == StaffRole.SUPER_ADMIN.value)
    )
    if existing_super is not None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail=(
                "A Super Admin already exists. Use the API to manage Admin roles; "
                "bootstrapping is only for the first one."
            ),
        )

    user = db.scalar(select(User).where(User.email == email.strip().lower()))
    if user is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            detail=f"No account with email {email!r}. Register the account first.",
        )

    already = db.scalar(
        select(UserStaffRole.id).where(
            UserStaffRole.user_id == user.id,
            UserStaffRole.role == StaffRole.SUPER_ADMIN.value,
        )
    )
    if already is not None:
        return StaffChange(user.id, StaffRole.SUPER_ADMIN, StaffAction.BOOTSTRAP, changed=False)

    # The CLI bootstrap writes its row directly instead of calling ``revoke_role``/
    # ``grant_role``, so the API-assignability guard never blocks the first Super Admin.
    db.add(
        UserStaffRole(
            user_id=user.id, role=StaffRole.SUPER_ADMIN.value, granted_by=user.id
        )
    )
    _record(
        db,
        actor_id=user.id,
        target_user_id=user.id,
        role=StaffRole.SUPER_ADMIN,
        action=StaffAction.BOOTSTRAP,
        actor_source="cli",
    )
    _commit_or_conflict(db)
    return StaffChange(user.id, StaffRole.SUPER_ADMIN, StaffAction.BOOTSTRAP, changed=True)


# --- audit log ----------------------------------------------------------------


def list_audit_events(
    db: Session, *, limit: int, offset: int
) -> tuple[list[StaffRoleAudit], int]:
    """Newest first. Actor and target names are resolved by the endpoint in one query."""
    total = int(db.scalar(select(func.count()).select_from(StaffRoleAudit)) or 0)
    items = list(
        db.scalars(
            select(StaffRoleAudit)
            .order_by(StaffRoleAudit.created_at.desc(), StaffRoleAudit.id.desc())
            .limit(limit)
            .offset(offset)
        ).all()
    )
    return items, total


# --- staff permissions (support / moderation) --------------------------------
#
# A permission is capability without a role: it opens one area of the back office and
# nothing else. Like staff roles it is read from the database on every request, so a
# revoke applies to an already-issued JWT.


def staff_permissions(db: Session, user_id: int) -> set[StaffPermission]:
    """The permissions granted directly to this account, right now."""
    rows = db.scalars(
        select(UserStaffPermission.permission).where(
            UserStaffPermission.user_id == user_id
        )
    ).all()
    return {StaffPermission(p) for p in rows}


def effective_permissions(db: Session, user_id: int) -> set[StaffPermission]:
    """Every permission this account may exercise right now.

    Two sources, both resolved per request:

    * a **Super Admin** implicitly holds every permission — the top role is never
      locked out of its own back office;
    * otherwise, the permissions granted to the account directly.

    An ``admin`` role alone grants **no** capability: an Admin is given support and/or
    moderation explicitly, which is what keeps the two duties separable.
    """
    roles = staff_roles(db, user_id)
    if StaffRole.SUPER_ADMIN in roles:
        return set(ALL_STAFF_PERMISSIONS)
    return staff_permissions(db, user_id)


def grant_permission(
    db: Session,
    *,
    actor: User | None,
    target_user_id: int,
    permission: StaffPermission,
    actor_source: str = "api",
) -> StaffChange:
    """Give an existing user one permission. Idempotent: holding it is a no-op."""
    _get_user_or_404(db, target_user_id)

    already = db.scalar(
        select(UserStaffPermission.id).where(
            UserStaffPermission.user_id == target_user_id,
            UserStaffPermission.permission == permission.value,
        )
    )
    if already is not None:
        return StaffChange(target_user_id, permission, StaffAction.GRANT, changed=False)

    db.add(
        UserStaffPermission(
            user_id=target_user_id,
            permission=permission.value,
            granted_by=actor.id if actor is not None else None,
        )
    )
    _record(
        db,
        actor_id=actor.id if actor is not None else None,
        target_user_id=target_user_id,
        role=permission,
        action=StaffAction.GRANT,
        actor_source=actor_source,
    )
    _commit_or_conflict(db)
    return StaffChange(target_user_id, permission, StaffAction.GRANT, changed=True)


def revoke_permission(
    db: Session,
    *,
    actor: User | None,
    target_user_id: int,
    permission: StaffPermission,
    actor_source: str = "api",
) -> StaffChange:
    """Remove one permission. Idempotent: not holding it is a no-op."""
    _get_user_or_404(db, target_user_id)

    held = db.scalars(
        select(UserStaffPermission).where(
            UserStaffPermission.user_id == target_user_id,
            UserStaffPermission.permission == permission.value,
        )
    ).first()
    if held is None:
        return StaffChange(target_user_id, permission, StaffAction.REVOKE, changed=False)

    db.delete(held)
    _record(
        db,
        actor_id=actor.id if actor is not None else None,
        target_user_id=target_user_id,
        role=permission,
        action=StaffAction.REVOKE,
        actor_source=actor_source,
    )
    _commit_or_conflict(db)
    return StaffChange(target_user_id, permission, StaffAction.REVOKE, changed=True)
