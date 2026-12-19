"""Admin-only user role and activation management routes."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.api.dependencies.auth import require_roles
from app.database.session import get_db
from app.models.user import User
from app.schemas.auth import RoleUpdateRequest, StatusUpdateRequest, UserResponse
from app.services.auth_service import update_user_role, update_user_status

router = APIRouter(prefix="/admin/users", tags=["admin-users"])


@router.patch(
    "/{user_id}/role",
    response_model=UserResponse,
    status_code=status.HTTP_200_OK,
    summary="Update a user's role (admin only)",
)
def change_user_role(
    user_id: uuid.UUID,
    payload: RoleUpdateRequest,
    db: Annotated[Session, Depends(get_db)],
    _admin: Annotated[User, Depends(require_roles("admin"))],
) -> User:
    """Update a user's role while protecting the last active administrator."""
    return update_user_role(db, user_id=user_id, new_role=payload.role)


@router.patch(
    "/{user_id}/status",
    response_model=UserResponse,
    status_code=status.HTTP_200_OK,
    summary="Activate or deactivate a user (admin only)",
)
def change_user_status(
    user_id: uuid.UUID,
    payload: StatusUpdateRequest,
    db: Annotated[Session, Depends(get_db)],
    _admin: Annotated[User, Depends(require_roles("admin"))],
) -> User:
    """Activate or deactivate a user while protecting the last active administrator."""
    return update_user_status(db, user_id=user_id, is_active=payload.is_active)
