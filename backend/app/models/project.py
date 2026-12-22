"""Projects (one per company or team), who belongs to them, and their API keys."""

import uuid
from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, String, false
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, CreatedAtMixin, UUIDPrimaryKeyMixin
from app.models.user import User


def project_id_column(*, primary_key: bool = False) -> Mapped[uuid.UUID]:
    """Column that says which project a row belongs to. Filled in when the row is saved."""
    return mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="RESTRICT"),
        nullable=False,
        primary_key=primary_key,
    )


class Project(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Everything one company or team can see."""

    __tablename__ = "projects"

    slug: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    # Python agents and environments run inside ProofLoop, so only trusted projects may add them.
    allow_local_code: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )


class ProjectMember(CreatedAtMixin, Base):
    """A user's access to a project."""

    __tablename__ = "project_members"
    __table_args__ = (
        CheckConstraint(
            "role IN ('admin', 'engineer', 'stakeholder', 'viewer')", name="valid_role"
        ),
    )

    project_id: Mapped[uuid.UUID] = project_id_column(primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
        index=True,
    )
    # None means the role of the user's account.
    role: Mapped[str | None] = mapped_column(String(32), nullable=True)

    user: Mapped["User"] = relationship()


class ApiKey(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Lets a company's own systems send traces. Only a hash of the key is stored."""

    __tablename__ = "api_keys"

    project_id: Mapped[uuid.UUID] = project_id_column()
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    # The first characters, so that people can tell their keys apart.
    prefix: Mapped[str] = mapped_column(String(16), nullable=False)
    key_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    created_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
