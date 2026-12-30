"""FastAPI HTTPBearer authentication and role-based authorization dependencies."""

import uuid
from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, Header, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import AppError
from app.core.security import decode_access_token
from app.database.project_scope import use_project
from app.database.session import get_db
from app.models.project import ApiKey
from app.models.user import User
from app.schemas.auth import UserRole
from app.services.project_service import enter_project, enter_with_api_key

bearer_scheme = HTTPBearer(
    auto_error=False,
    description="Paste a JWT access token obtained from POST /api/v1/auth/login.",
)


def _get_app_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(_get_app_settings)],
) -> User:
    """Validate Bearer JWT and load the authoritative user record from PostgreSQL."""
    use_project(db, None)
    if (
        credentials is None
        or credentials.scheme.lower() != "bearer"
        or not credentials.credentials.strip()
    ):
        raise AppError(
            code="NOT_AUTHENTICATED",
            message="Authentication credentials were not provided.",
            status_code=status.HTTP_401_UNAUTHORIZED,
            headers={"WWW-Authenticate": "Bearer"},
        )

    payload = decode_access_token(credentials.credentials, settings=settings)
    sub = payload.get("sub")
    try:
        user_id = uuid.UUID(str(sub))
    except (ValueError, TypeError) as exc:
        raise AppError(
            code="INVALID_TOKEN",
            message="Invalid or expired authentication token.",
            status_code=status.HTTP_401_UNAUTHORIZED,
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    user = db.get(User, user_id)
    if user is None:
        raise AppError(
            code="INVALID_TOKEN",
            message="Invalid or expired authentication token.",
            status_code=status.HTTP_401_UNAUTHORIZED,
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not user.is_active:
        raise AppError(
            code="USER_INACTIVE",
            message="User account is inactive.",
            status_code=status.HTTP_403_FORBIDDEN,
        )

    return user


def _forbidden() -> AppError:
    return AppError(
        code="FORBIDDEN",
        message="You do not have permission to perform this action.",
        status_code=status.HTTP_403_FORBIDDEN,
    )


def require_operator(current_user: Annotated[User, Depends(get_current_user)]) -> User:
    """Allow only admin accounts, which run ProofLoop itself. Not the admins of one project."""
    if current_user.role != "admin":
        raise _forbidden()
    return current_user


def require_roles(*allowed_roles: UserRole) -> Callable[..., User]:
    """Limit the request to one project, and check the user's role in it.

    The project is named by the X-Project-ID header. Without it, the user's oldest one is used.
    """
    if not allowed_roles:
        raise ValueError("require_roles() requires at least one allowed role.")

    def _role_checker(
        current_user: Annotated[User, Depends(get_current_user)],
        db: Annotated[Session, Depends(get_db)],
        x_project_id: Annotated[str | None, Header()] = None,
    ) -> User:
        if enter_project(db, user=current_user, requested=x_project_id) not in allowed_roles:
            raise _forbidden()
        return current_user

    return _role_checker


def require_api_key(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    db: Annotated[Session, Depends(get_db)],
) -> ApiKey:
    """Accept a project API key and limit the request to its project."""
    use_project(db, None)
    if credentials is None or not credentials.credentials.strip():
        raise AppError(
            code="NOT_AUTHENTICATED",
            message="Send a project API key as a Bearer token.",
            status_code=status.HTTP_401_UNAUTHORIZED,
            headers={"WWW-Authenticate": "Bearer"},
        )
    return enter_with_api_key(db, key=credentials.credentials.strip())
