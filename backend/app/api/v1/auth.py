"""Authentication endpoints: register and login."""

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.api.deps import DbSession
from app.core.security import access_token_expires_in, create_access_token, hash_password, verify_dummy_password, verify_password
from app.models.user import User, UserRole
from app.schemas.auth import Token, UserLogin, UserRead, UserRegister

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post(
    "/register",
    response_model=UserRead,
    status_code=status.HTTP_201_CREATED,
    summary="Register an account with one or more roles",
    responses={409: {"description": "Email already registered"}},
)
def register(payload: UserRegister, db: DbSession) -> UserRead:
    existing = db.scalar(select(User.id).where(User.email == payload.email))
    if existing is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="Email already registered")

    user = User(
        name=payload.name,
        email=payload.email,
        password_hash=hash_password(payload.password),
        roles=[UserRole(role=role.value) for role in payload.roles],
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        # Handles races between the SELECT above and another concurrent insert.
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, detail="Email already registered") from None
    db.refresh(user)
    return UserRead.from_user(user)


@router.post(
    "/login",
    response_model=Token,
    summary="Exchange email + password for a JWT access token",
    responses={401: {"description": "Invalid email or password"}},
)
def login(payload: UserLogin, db: DbSession) -> Token:
    user = db.scalar(select(User).where(User.email == payload.email))
    if user is None:
        verify_dummy_password(payload.password)
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not verify_password(payload.password, user.password_hash):
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return Token(
        access_token=create_access_token(user.id),
        expires_in=access_token_expires_in(),
    )
