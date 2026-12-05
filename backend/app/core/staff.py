"""Internal staff roles.

Staff roles are **not** account roles. The eight public roles in
:mod:`app.core.roles` are chosen by whoever registers, so storing an
administrative role there would let anyone grant themselves access. Staff
roles live in their own table (``user_staff_roles``), are granted only by a
Super Admin or the bootstrap command, and are resolved from the database on
every request rather than from the JWT.
"""

from enum import StrEnum


class StaffRole(StrEnum):
    ADMIN = "admin"
    SUPER_ADMIN = "super_admin"


ALL_STAFF_ROLES: tuple[StaffRole, ...] = tuple(StaffRole)

#: Staff roles a Super Admin may grant or revoke over the API. ``super_admin`` is
#: deliberately absent: it is created only by the bootstrap command, so there is no
#: API path that can mint a second one or escalate an Admin to Super Admin.
API_ASSIGNABLE_STAFF_ROLES: tuple[StaffRole, ...] = (StaffRole.ADMIN,)


class StaffAction(StrEnum):
    """What happened to a staff role, as recorded in the audit log."""

    BOOTSTRAP = "bootstrap"
    GRANT = "grant"
    REVOKE = "revoke"


class StaffPermission(StrEnum):
    """Internal capabilities, granted independently of any staff role.

    These are *not* roles: a permission grants access to one area of the back office and
    nothing else, so a support operator cannot moderate and a moderator cannot open the
    payment review. Both are resolved from the database on every request.
    """

    SUPPORT = "support"
    MODERATION = "moderation"


ALL_STAFF_PERMISSIONS: tuple[StaffPermission, ...] = tuple(StaffPermission)
