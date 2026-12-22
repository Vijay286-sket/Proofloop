"""Projects, and the members and API keys of the project named in X-Project-ID."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.api.dependencies.auth import get_current_user, require_operator, require_roles
from app.database.session import get_db
from app.models.project import ApiKey
from app.models.user import User
from app.schemas.project import (
    ApiKeyCreatedResponse,
    ApiKeyCreateRequest,
    ApiKeyResponse,
    MemberAddRequest,
    MemberResponse,
    ProjectCreateRequest,
    ProjectResponse,
)
from app.services import project_service

router = APIRouter(tags=["projects"])

DbSession = Annotated[Session, Depends(get_db)]
ProjectAdmin = Annotated[User, Depends(require_roles("admin"))]


@router.get("/projects", response_model=list[ProjectResponse], summary="List my projects")
def get_projects(
    db: DbSession, user: Annotated[User, Depends(get_current_user)]
) -> list[ProjectResponse]:
    """List the projects that the current user can open."""
    return project_service.list_projects(db, user=user)


@router.post(
    "/projects",
    response_model=ProjectResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a project (ProofLoop operators only)",
)
def create_project(
    payload: ProjectCreateRequest,
    db: DbSession,
    _operator: Annotated[User, Depends(require_operator)],
) -> ProjectResponse:
    """Create an empty project."""
    return project_service.create_project(db, payload=payload)


@router.get("/project/members", response_model=list[MemberResponse], summary="List members")
def get_members(db: DbSession, _admin: ProjectAdmin) -> list[MemberResponse]:
    """List who can open this project. ProofLoop operators always can and are not listed."""
    return project_service.list_members(db)


@router.post(
    "/project/members",
    response_model=MemberResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Add a member or change their role",
)
def add_member(payload: MemberAddRequest, db: DbSession, _admin: ProjectAdmin) -> MemberResponse:
    """Give somebody with an account access to this project."""
    return project_service.add_member(db, payload=payload)


@router.delete(
    "/project/members/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove a member",
)
def remove_member(user_id: uuid.UUID, db: DbSession, _admin: ProjectAdmin) -> None:
    """Take away somebody's access to this project."""
    project_service.remove_member(db, user_id=user_id)


@router.get("/project/api-keys", response_model=list[ApiKeyResponse], summary="List API keys")
def get_api_keys(db: DbSession, _admin: ProjectAdmin) -> list[ApiKey]:
    """List keys, including revoked ones."""
    return project_service.list_api_keys(db)


@router.post(
    "/project/api-keys",
    response_model=ApiKeyCreatedResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create an API key",
)
def create_api_key(
    payload: ApiKeyCreateRequest, db: DbSession, admin: ProjectAdmin
) -> ApiKeyCreatedResponse:
    """Create a key and show it once."""
    row, key = project_service.create_api_key(db, name=payload.name, user_id=admin.id)
    shown = ApiKeyResponse.model_validate(row)
    return ApiKeyCreatedResponse(**shown.model_dump(), key=key)


@router.delete(
    "/project/api-keys/{key_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Revoke an API key",
)
def revoke_api_key(key_id: uuid.UUID, db: DbSession, _admin: ProjectAdmin) -> None:
    """Stop a key from working."""
    project_service.revoke_api_key(db, key_id=key_id)
