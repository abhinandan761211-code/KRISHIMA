"""Staff roles and their audit log (internal Admin / Super Admin)

Adds two tables, deliberately separate from ``user_roles``:

* ``user_staff_roles`` — who holds ``admin`` / ``super_admin``. Public registration
  writes to ``user_roles`` only, so no API path there can mint staff access.
* ``staff_role_audit`` — actor, target, role, action and timestamp for every change.

``uq_staff_role_audit_event`` is what makes a repeated identical request a no-op: the
n-th grant of one role to one user is ``(role, 'grant', action_seq=n)``, so a retried
request collides instead of appending a second event.

No data is seeded: the first Super Admin is created by ``python -m app.cli bootstrap-super-admin``,
because a migration cannot know which account should hold it.

Revision ID: 0026_staff_roles
Revises: 0025_shop_orders
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0026_staff_roles"
down_revision: str | None = "0025_shop_orders"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_STAFF_ROLES = "('admin', 'super_admin')"
_STAFF_ACTIONS = "('bootstrap', 'grant', 'revoke')"


def upgrade() -> None:
    op.create_table(
        "user_staff_roles",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        # CASCADE: deleting an account removes its staff access with it.
        sa.Column(
            "user_id",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("role", sa.String(length=32), nullable=False),
        # SET NULL: the grant history survives the grantor's account being deleted.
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
        sa.UniqueConstraint("user_id", "role", name="uq_user_staff_roles_user_id_role"),
        sa.CheckConstraint(f"role IN {_STAFF_ROLES}", name="ck_user_staff_roles_role_allowed"),
    )
    op.create_index("ix_user_staff_roles_user_id", "user_staff_roles", ["user_id"])

    op.create_table(
        "staff_role_audit",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "actor_id",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "target_user_id",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("role", sa.String(length=32), nullable=False),
        sa.Column("action", sa.String(length=16), nullable=False),
        sa.Column("action_seq", sa.SmallInteger(), nullable=False, server_default="1"),
        sa.Column(
            "actor_source", sa.String(length=16), nullable=False, server_default="api"
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint(
            "target_user_id",
            "role",
            "action",
            "action_seq",
            name="uq_staff_role_audit_event",
        ),
        sa.CheckConstraint(f"role IN {_STAFF_ROLES}", name="ck_staff_role_audit_role_allowed"),
        sa.CheckConstraint(
            f"action IN {_STAFF_ACTIONS}", name="ck_staff_role_audit_action_allowed"
        ),
        sa.CheckConstraint("action_seq > 0", name="ck_staff_role_audit_seq_positive"),
    )
    op.create_index("ix_staff_role_audit_actor_id", "staff_role_audit", ["actor_id"])
    op.create_index(
        "ix_staff_role_audit_target_user_id", "staff_role_audit", ["target_user_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_staff_role_audit_target_user_id", table_name="staff_role_audit")
    op.drop_index("ix_staff_role_audit_actor_id", table_name="staff_role_audit")
    op.drop_table("staff_role_audit")
    op.drop_index("ix_user_staff_roles_user_id", table_name="user_staff_roles")
    op.drop_table("user_staff_roles")
