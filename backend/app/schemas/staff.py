"""Schemas for staff role management and the staff audit log."""

from datetime import datetime

from pydantic import BaseModel, Field

from app.core.staff import StaffAction, StaffPermission, StaffRole


class StaffRoleRead(BaseModel):
    user_id: int
    role: StaffRole
    action: StaffAction
    # False when the request was an idempotent repeat: nothing was written.
    changed: bool


class StaffPermissionRead(BaseModel):
    """Outcome of a permission grant/revoke."""

    user_id: int
    permission: StaffPermission
    action: StaffAction
    changed: bool


class StaffRolesRead(BaseModel):
    """The staff roles one account holds right now.

    Lets a console confirm a revocation without holding a token whose *claims* still
    say otherwise — the answer comes from the database on every call.
    """

    user_id: int
    roles: list[StaffRole]
    is_staff: bool
    is_super_admin: bool
    # Effective permissions: what the account can actually do, after implicit grants.
    permissions: list[StaffPermission] = []


class StaffAuditRead(BaseModel):
    id: int
    actor_id: int | None
    actor_name: str | None
    actor_source: str
    target_user_id: int
    target_name: str | None
    # A staff role (``admin``) or a staff permission (``support`` / ``moderation``).
    role: str
    action: StaffAction
    action_seq: int
    created_at: datetime


class StaffAuditPage(BaseModel):
    items: list[StaffAuditRead]
    total: int
    limit: int = Field(ge=1, le=100)
    offset: int = Field(ge=0)
