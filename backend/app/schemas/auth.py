"""Pydantic v2 request/response schemas for accounts and authentication."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.core.roles import Role, PUBLIC_ROLES

PASSWORD_MIN_LENGTH = 8
PASSWORD_MAX_LENGTH = 128


class UserRegister(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    email: EmailStr
    password: str = Field(min_length=PASSWORD_MIN_LENGTH, max_length=PASSWORD_MAX_LENGTH)
    # Only public roles: the enum cannot express ``admin`` / ``super_admin``, so a staff
    # role sent here is a 422 rather than a self-granted privilege. Staff roles are
    # granted by a Super Admin (or the bootstrap CLI) and never through registration.
    roles: list[Role] = Field(min_length=1)

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("name must not be blank")
        return value

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        return value.strip().lower()

    @field_validator("roles")
    @classmethod
    def unique_roles(cls, value: list[Role]) -> list[Role]:
        # Preserve the caller's order but drop duplicates.
        seen: dict[Role, None] = {}
        for role in value:
            seen.setdefault(role, None)
        return list(seen)

    @field_validator("roles")
    @classmethod
    def public_roles_only(cls, value: list[Role]) -> list[Role]:
        # Defence in depth: even if ``Role`` later grew a non-public member, this keeps
        # registration to the public set explicitly rather than by omission.
        for role in value:
            if role not in PUBLIC_ROLES:
                raise ValueError(f"{role.value!r} cannot be chosen at registration")
        return value


class UserLogin(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=PASSWORD_MAX_LENGTH)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        return value.strip().lower()


class UserSupport(BaseModel):
    """Whether this account may open the pilot support desk.

    Derived from ``SUPPORT_OPERATOR_IDS`` on the server, never from the client, so
    the UI can hide the link without being able to grant itself access.
    """

    is_operator: bool = False
    # Whether this account may open the moderation page. Derived from
    # ``MODERATOR_USER_IDS`` on the server; the UI only uses it to show the link.
    is_moderator: bool = False


class UserRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    email: EmailStr
    roles: list[Role]
    created_at: datetime
    support: UserSupport = Field(default_factory=UserSupport)

    @classmethod
    def from_user(
        cls, user: object, *, support_operator: bool = False, moderator: bool = False
    ) -> "UserRead":
        return cls(
            id=user.id,  # type: ignore[attr-defined]
            name=user.name,  # type: ignore[attr-defined]
            email=user.email,  # type: ignore[attr-defined]
            roles=user.role_values,  # type: ignore[attr-defined]
            created_at=user.created_at,  # type: ignore[attr-defined]
            support=UserSupport(is_operator=support_operator, is_moderator=moderator),
        )


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int = Field(description="Access token lifetime in seconds")


class HealthStatus(BaseModel):
    status: str
    database: str
