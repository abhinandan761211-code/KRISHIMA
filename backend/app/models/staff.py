"""Staff roles, staff permissions and the staff audit log.

Three tables, all internal:

* ``user_staff_roles`` — one row per (user, staff role). Separate from ``user_roles`` so
  a public role can never be confused with staff access.
* ``user_staff_permissions`` — one row per (user, ``support`` / ``moderation``). Capability
  without a role: an Admin may hold support and not moderation, and vice versa.
* ``staff_role_audit`` — append-only record of who changed whose staff role **or
  permission**, and when. ``action_seq`` makes repeats idempotent: the *n*-th grant of the
  same subject to the same user is ``(subject, action, action_seq=n)``, so a retried
  request conflicts on the unique constraint instead of adding a second event. A
  grant → revoke → grant cycle therefore has seq 1, 1, 2.
"""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    SmallInteger,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

# Kept as SQL text so the model and the migration cannot drift apart silently.
_STAFF_ROLES = "('admin', 'super_admin')"
_STAFF_ACTIONS = "('bootstrap', 'grant', 'revoke')"
_STAFF_PERMISSIONS = "('support', 'moderation')"


class UserStaffRole(Base):
    __tablename__ = "user_staff_roles"
    __table_args__ = (
        UniqueConstraint("user_id", "role", name="uq_user_staff_roles_user_id_role"),
        CheckConstraint(f"role IN {_STAFF_ROLES}", name="ck_user_staff_roles_role_allowed"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    role: Mapped[str] = mapped_column(String(32), nullable=False)
    granted_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class UserStaffPermission(Base):
    """A capability granted to an account, independent of its staff role."""

    __tablename__ = "user_staff_permissions"
    __table_args__ = (
        UniqueConstraint(
            "user_id", "permission", name="uq_user_staff_permissions_user_perm"
        ),
        CheckConstraint(
            f"permission IN {_STAFF_PERMISSIONS}",
            name="ck_user_staff_permissions_permission_allowed",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    permission: Mapped[str] = mapped_column(String(32), nullable=False)
    granted_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class StaffRoleAudit(Base):
    __tablename__ = "staff_role_audit"
    __table_args__ = (
        # Idempotency key for the log: the n-th (subject, action) for a target user.
        # ``role`` holds either a staff role or a staff permission name.
        UniqueConstraint(
            "target_user_id",
            "role",
            "action",
            "action_seq",
            name="uq_staff_role_audit_event",
        ),
        CheckConstraint(
            f"role IN {_STAFF_ROLES} OR role IN {_STAFF_PERMISSIONS}",
            name="ck_staff_role_audit_role_allowed",
        ),
        CheckConstraint(
            f"action IN {_STAFF_ACTIONS}", name="ck_staff_role_audit_action_allowed"
        ),
        CheckConstraint("action_seq > 0", name="ck_staff_role_audit_seq_positive"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    # The staff member who made the change. Nullable only because a deleted actor
    # must not erase the history of what they did.
    actor_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    target_user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # A staff role (``admin``) or a staff permission (``support``, ``moderation``).
    role: Mapped[str] = mapped_column(String(32), nullable=False)
    action: Mapped[str] = mapped_column(String(16), nullable=False)
    # 1 for the first event of its kind, 2 for a re-grant after a revoke, and so on.
    action_seq: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, server_default="1"
    )
    # ``bootstrap`` is run from the CLI, where there is no authenticated actor.
    actor_source: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default="api"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
