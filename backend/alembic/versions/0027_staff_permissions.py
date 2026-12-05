"""Staff permissions: database-backed support and moderation access

Adds the capability table the support desk, payment reconciliation and post moderation
read instead of the ``SUPPORT_OPERATOR_IDS`` / ``MODERATOR_USER_IDS`` allowlists, and
widens the audit check so a permission change is logged in the same table as a role
change.

* ``user_staff_permissions`` — ``(user_id, permission)`` unique, where ``permission`` is
  ``support`` or ``moderation``. Held independently of a staff role.
* ``staff_role_audit.role`` now accepts ``support`` / ``moderation`` as well as the two
  staff roles. The column keeps its name so existing rows and the unique idempotency key
  (``target_user_id, role, action, action_seq``) work unchanged.

No data is seeded. Accounts currently listed in the two environment allowlists keep their
access because the allowlists remain honoured as a compatibility source; a Super Admin can
then grant the equivalent permission through the API and the allowlist entry can be
dropped. See ``docs/staff-permissions.md``.

Revision ID: 0027_staff_permissions
Revises: 0026_staff_roles
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0027_staff_permissions"
down_revision: str | None = "0026_staff_roles"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_STAFF_ROLES = "('admin', 'super_admin')"
_STAFF_PERMISSIONS = "('support', 'moderation')"


def upgrade() -> None:
    op.create_table(
        "user_staff_permissions",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "user_id",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("permission", sa.String(length=32), nullable=False),
        sa.Column(
            "granted_by",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint(
            "user_id", "permission", name="uq_user_staff_permissions_user_perm"
        ),
        sa.CheckConstraint(
            f"permission IN {_STAFF_PERMISSIONS}",
            name="ck_user_staff_permissions_permission_allowed",
        ),
    )
    op.create_index(
        "ix_user_staff_permissions_user_id", "user_staff_permissions", ["user_id"]
    )

    # The audit log records permission changes too, so ``role`` must accept them.
    op.drop_constraint(
        "ck_staff_role_audit_role_allowed", "staff_role_audit", type_="check"
    )
    op.create_check_constraint(
        "ck_staff_role_audit_role_allowed",
        "staff_role_audit",
        f"role IN {_STAFF_ROLES} OR role IN {_STAFF_PERMISSIONS}",
    )


def downgrade() -> None:
    # A permission event cannot be represented by the narrower constraint, so those rows
    # must go before it is restored. Role events are left untouched.
    op.execute(
        f"DELETE FROM staff_role_audit WHERE role IN {_STAFF_PERMISSIONS}"
    )
    op.drop_constraint(
        "ck_staff_role_audit_role_allowed", "staff_role_audit", type_="check"
    )
    op.create_check_constraint(
        "ck_staff_role_audit_role_allowed",
        "staff_role_audit",
        f"role IN {_STAFF_ROLES}",
    )
    op.drop_index(
        "ix_user_staff_permissions_user_id", table_name="user_staff_permissions"
    )
    op.drop_table("user_staff_permissions")
