"""Projects, their members and their API keys."""

import hashlib
import secrets
import uuid
from datetime import UTC, datetime

from fastapi import status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.core.exceptions import AppError
from app.database.project_scope import current_project_id, use_project
from app.models.project import ApiKey, Project, ProjectMember
from app.models.user import User
from app.schemas.project import (
    MemberAddRequest,
    MemberResponse,
    ProjectCreateRequest,
    ProjectResponse,
)

KEY_START = "plk_"


def _my_projects(db: Session, user: User) -> list[tuple[Project, str]]:
    """List a user's projects and role in each, oldest first. Operators have them all."""
    if user.role == "admin":
        every = db.scalars(select(Project).order_by(Project.created_at, Project.id))
        return [(project, "admin") for project in every]
    rows = db.execute(
        select(Project, ProjectMember.role)
        .join(ProjectMember, ProjectMember.project_id == Project.id)
        .where(ProjectMember.user_id == user.id)
        .order_by(Project.created_at, Project.id)
    )
    return [(project, role or user.role) for project, role in rows]


def list_projects(db: Session, *, user: User) -> list[ProjectResponse]:
    """List the projects that a user can open."""
    return [
        ProjectResponse(
            id=p.id, slug=p.slug, name=p.name, allow_local_code=p.allow_local_code, role=role
        )
        for p, role in _my_projects(db, user)
    ]


def enter_project(db: Session, *, user: User, requested: str | None) -> str:
    """Limit the session to one project and return the user's role in it."""
    mine = _my_projects(db, user)
    if not mine:
        raise AppError(
            code="NO_PROJECT",
            message="You are not in a project yet. Ask an admin to add you.",
            status_code=status.HTTP_403_FORBIDDEN,
        )
    for project, role in mine:
        if requested is None or str(project.id) == requested:
            use_project(db, project.id)
            return role
    # The same answer whether or not it exists.
    raise AppError(
        code="PROJECT_NOT_FOUND",
        message="Project not found.",
        status_code=status.HTTP_404_NOT_FOUND,
    )


def create_project(db: Session, *, payload: ProjectCreateRequest) -> ProjectResponse:
    """Create an empty project."""
    project = Project(**payload.model_dump())
    db.add(project)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise AppError(
            code="DUPLICATE_PROJECT_SLUG",
            message=f"A project with slug '{payload.slug}' already exists.",
            status_code=status.HTTP_409_CONFLICT,
        ) from exc
    return ProjectResponse(id=project.id, role="admin", **payload.model_dump())


def require_local_code(db: Session) -> None:
    """Refuse code that would run inside ProofLoop, unless this project is trusted with it."""
    project = db.get(Project, current_project_id(db))
    if project is None or not project.allow_local_code:
        raise AppError(
            code="LOCAL_CODE_NOT_ALLOWED",
            message=(
                "This project cannot run code on ProofLoop's server. "
                "Connect the agent by URL or send its traces instead."
            ),
            status_code=status.HTTP_403_FORBIDDEN,
        )


def list_members(db: Session) -> list[MemberResponse]:
    """List who can open the current project."""
    members = db.scalars(select(ProjectMember).options(joinedload(ProjectMember.user)))
    return sorted(
        (
            MemberResponse(
                user_id=member.user_id,
                email=member.user.email,
                full_name=member.user.full_name,
                role=member.role or member.user.role,
            )
            for member in members
        ),
        key=lambda member: member.email,
    )


def add_member(db: Session, *, payload: MemberAddRequest) -> MemberResponse:
    """Add somebody to the current project, or change their role in it."""
    user = db.scalar(select(User).where(User.email == payload.email.strip()))
    if user is None:
        raise AppError(
            code="USER_NOT_FOUND",
            message="Nobody has an account with this email. Ask them to register first.",
            status_code=status.HTTP_404_NOT_FOUND,
        )
    project_id = current_project_id(db)
    member = db.get(ProjectMember, (project_id, user.id))
    if member is None:
        member = ProjectMember(project_id=project_id, user_id=user.id)
        db.add(member)
    member.role = payload.role
    db.commit()
    return MemberResponse(
        user_id=user.id, email=user.email, full_name=user.full_name, role=payload.role
    )


def remove_member(db: Session, *, user_id: uuid.UUID) -> None:
    """Take away somebody's access to the current project."""
    member = db.get(ProjectMember, (current_project_id(db), user_id))
    if member is None:
        raise AppError(
            code="MEMBER_NOT_FOUND",
            message="This person is not in the project.",
            status_code=status.HTTP_404_NOT_FOUND,
        )
    db.delete(member)
    db.commit()


def _hash(key: str) -> str:
    # The key is long and random, so a fast hash is safe here, unlike for a password.
    return hashlib.sha256(key.encode()).hexdigest()


def create_api_key(db: Session, *, name: str, user_id: uuid.UUID) -> tuple[ApiKey, str]:
    """Create a key. The second value is the key itself, which cannot be read again."""
    key = KEY_START + secrets.token_urlsafe(32)
    row = ApiKey(name=name, prefix=key[:10], key_hash=_hash(key), created_by=user_id)
    db.add(row)
    db.commit()
    return row, key


def list_api_keys(db: Session) -> list[ApiKey]:
    """List the current project's keys, newest first."""
    return list(db.scalars(select(ApiKey).order_by(ApiKey.created_at.desc(), ApiKey.id)))


def revoke_api_key(db: Session, *, key_id: uuid.UUID) -> None:
    """Stop a key from working. It stays listed."""
    row = db.get(ApiKey, key_id)
    if row is None:
        raise AppError(
            code="API_KEY_NOT_FOUND",
            message="API key not found.",
            status_code=status.HTTP_404_NOT_FOUND,
        )
    row.revoked_at = row.revoked_at or datetime.now(UTC)
    db.commit()


def enter_with_api_key(db: Session, *, key: str) -> ApiKey:
    """Limit the session to the key's project."""
    row = db.scalar(
        select(ApiKey).where(ApiKey.key_hash == _hash(key), ApiKey.revoked_at.is_(None))
    )
    if row is None:
        raise AppError(
            code="INVALID_API_KEY",
            message="This API key does not exist or was revoked.",
            status_code=status.HTTP_401_UNAUTHORIZED,
            headers={"WWW-Authenticate": "Bearer"},
        )
    row.last_used_at = datetime.now(UTC)
    db.commit()
    use_project(db, row.project_id)
    return row
