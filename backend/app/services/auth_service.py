"""Authentication, registration, admin bootstrap, and RBAC user management services."""

import uuid

from fastapi import status
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import AppError
from app.core.security import (
    DUMMY_PASSWORD_HASH,
    create_access_token,
    hash_password,
    verify_password,
)
from app.models.user import User
from app.schemas.auth import LoginRequest, RegisterRequest, TokenResponse, UserRole


def register_user(db: Session, payload: RegisterRequest) -> User:
    """Register a new user with the default 'viewer' role."""
    user = User(
        email=str(payload.email),
        full_name=payload.full_name,
        role="viewer",
        hashed_password=hash_password(payload.password),
        is_active=True,
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise AppError(
            code="EMAIL_ALREADY_REGISTERED",
            message="An account with this email already exists.",
            status_code=status.HTTP_409_CONFLICT,
        ) from exc
    db.refresh(user)
    return user


def authenticate_user(db: Session, payload: LoginRequest, settings: Settings) -> TokenResponse:
    """Verify credentials and issue a 15-minute HS256 JWT access token."""
    user = db.scalars(select(User).where(User.email == str(payload.email))).first()

    if user is None or user.hashed_password is None:
        # Constant-time mitigation against user enumeration via timing.
        verify_password(payload.password, DUMMY_PASSWORD_HASH)
        raise AppError(
            code="INVALID_CREDENTIALS",
            message="Invalid email or password.",
            status_code=status.HTTP_401_UNAUTHORIZED,
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not verify_password(payload.password, user.hashed_password):
        raise AppError(
            code="INVALID_CREDENTIALS",
            message="Invalid email or password.",
            status_code=status.HTTP_401_UNAUTHORIZED,
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not user.is_active:
        raise AppError(
            code="USER_INACTIVE",
            message="User account is inactive.",
            status_code=status.HTTP_403_FORBIDDEN,
        )

    token, expires_in = create_access_token(
        user_id=user.id,
        role=user.role,
        settings=settings,
    )
    return TokenResponse(access_token=token, token_type="bearer", expires_in=expires_in)


def _lock_active_admin_ids(db: Session) -> list[uuid.UUID]:
    """Acquire deterministic FOR UPDATE row locks on all active administrator accounts."""
    stmt = (
        select(User.id)
        .where(User.role == "admin", User.is_active.is_(True))
        .order_by(User.id)
        .with_for_update()
    )
    return list(db.scalars(stmt).all())


def _lock_user_by_id(db: Session, user_id: uuid.UUID) -> User:
    """Acquire a FOR UPDATE row lock on the target user or raise 404."""
    user = db.scalars(select(User).where(User.id == user_id).with_for_update()).first()
    if user is None:
        db.rollback()
        raise AppError(
            code="USER_NOT_FOUND",
            message="User not found.",
            status_code=status.HTTP_404_NOT_FOUND,
        )
    return user


def update_user_role(db: Session, *, user_id: uuid.UUID, new_role: UserRole) -> User:
    """Update a user's role while protecting the last active administrator."""
    active_admin_ids = _lock_active_admin_ids(db)
    target = _lock_user_by_id(db, user_id)

    if (
        target.role == "admin"
        and target.is_active
        and new_role != "admin"
        and len(active_admin_ids) <= 1
        and target.id in active_admin_ids
    ):
        db.rollback()
        raise AppError(
            code="LAST_ADMIN_PROTECTED",
            message="Cannot demote the last active administrator.",
            status_code=status.HTTP_409_CONFLICT,
        )

    target.role = new_role
    db.commit()
    db.refresh(target)
    return target


def update_user_status(db: Session, *, user_id: uuid.UUID, is_active: bool) -> User:
    """Activate or deactivate a user while protecting the last active administrator."""
    active_admin_ids = _lock_active_admin_ids(db)
    target = _lock_user_by_id(db, user_id)

    if (
        target.role == "admin"
        and target.is_active
        and not is_active
        and len(active_admin_ids) <= 1
        and target.id in active_admin_ids
    ):
        db.rollback()
        raise AppError(
            code="LAST_ADMIN_PROTECTED",
            message="Cannot deactivate the last active administrator.",
            status_code=status.HTTP_409_CONFLICT,
        )

    target.is_active = is_active
    db.commit()
    db.refresh(target)
    return target


def bootstrap_first_admin(
    db: Session,
    *,
    email: str,
    full_name: str,
    password: str,
) -> User:
    """Create the initial administrator account if no administrator exists yet."""
    normalized_email = email.strip().lower()
    cleaned_name = full_name.strip()
    if not normalized_email or "@" not in normalized_email:
        raise AppError(
            code="INVALID_EMAIL",
            message="A valid administrator email is required.",
            status_code=status.HTTP_400_BAD_REQUEST,
        )
    if not cleaned_name:
        raise AppError(
            code="INVALID_NAME",
            message="Administrator full name must not be blank.",
            status_code=status.HTTP_400_BAD_REQUEST,
        )
    if len(password) < 10 or len(password) > 128 or not password.strip():
        raise AppError(
            code="WEAK_PASSWORD",
            message="Administrator password must be 10-128 non-blank characters.",
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    # Serialize concurrent bootstrap attempts even when the users table has 0 admins.
    db.execute(text("SELECT pg_advisory_xact_lock(70420001)"))
    existing_admin = db.scalars(select(User.id).where(User.role == "admin").limit(1)).first()
    if existing_admin is not None:
        db.rollback()
        raise AppError(
            code="ADMIN_ALREADY_EXISTS",
            message="An administrator account already exists; bootstrap refused.",
            status_code=status.HTTP_409_CONFLICT,
        )

    admin = User(
        email=normalized_email,
        full_name=cleaned_name,
        role="admin",
        hashed_password=hash_password(password),
        is_active=True,
    )
    db.add(admin)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise AppError(
            code="EMAIL_ALREADY_REGISTERED",
            message="An account with this email already exists.",
            status_code=status.HTTP_409_CONFLICT,
        ) from exc
    db.refresh(admin)
    return admin
