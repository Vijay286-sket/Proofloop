"""Test-only setup shared by every test file."""

from typing import Any

from sqlalchemy import Connection, event

from app.database.project_scope import DEFAULT_PROJECT_ID
from app.models.project import ProjectMember
from app.models.user import User


@event.listens_for(User, "after_insert")
def _join_default_project(_mapper: Any, connection: Connection, user: User) -> None:
    """Most tests are not about projects, so their users start in the default one."""
    if not user.email.startswith("outsider"):
        connection.execute(
            ProjectMember.__table__.insert().values(project_id=DEFAULT_PROJECT_ID, user_id=user.id)
        )
