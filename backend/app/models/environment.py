"""Environments (pretend worlds) and their immutable versions."""

import uuid
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, CreatedAtMixin, ImmutableRecordMixin, UUIDPrimaryKeyMixin
from app.models.project import project_id_column


class Environment(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """A pretend world that agents can be tested in."""

    __tablename__ = "environments"
    __table_args__ = (UniqueConstraint("project_id", "slug", name="uq_environments_project_slug"),)

    project_id: Mapped[uuid.UUID] = project_id_column()
    slug: Mapped[str] = mapped_column(String(100), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )

    versions: Mapped[list["EnvironmentVersion"]] = relationship(
        back_populates="environment",
        passive_deletes=True,
        order_by="EnvironmentVersion.version_number",
    )


class EnvironmentVersion(UUIDPrimaryKeyMixin, CreatedAtMixin, ImmutableRecordMixin, Base):
    """The exact code and tools of an environment at one point in time."""

    __tablename__ = "environment_versions"
    __table_args__ = (
        UniqueConstraint(
            "environment_id", "version_number", name="uq_environment_versions_environment_version"
        ),
        CheckConstraint("version_number >= 1", name="positive_version_number"),
    )

    environment_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("environments.id", ondelete="RESTRICT"), nullable=False
    )
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    entrypoint: Mapped[str] = mapped_column(String(300), nullable=False)
    tools: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    source_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )

    environment: Mapped["Environment"] = relationship(back_populates="versions")
