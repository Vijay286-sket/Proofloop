"""Test scenario, immutable scenario version, and policy-version binding models."""

import uuid
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    Integer,
    PrimaryKeyConstraint,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import (
    Base,
    CreatedAtMixin,
    ImmutableRecordMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
)
from app.models.project import project_id_column

if TYPE_CHECKING:
    from app.models.environment import EnvironmentVersion
    from app.models.policy import PolicyVersion


class Scenario(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Logical evaluation scenario and failure category."""

    __tablename__ = "scenarios"
    __table_args__ = (UniqueConstraint("project_id", "slug", name="uq_scenarios_project_slug"),)

    project_id: Mapped[uuid.UUID] = project_id_column()
    slug: Mapped[str] = mapped_column(String(100), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )

    versions: Mapped[list["ScenarioVersion"]] = relationship(
        back_populates="scenario",
        passive_deletes=True,
    )


class ScenarioVersion(UUIDPrimaryKeyMixin, CreatedAtMixin, ImmutableRecordMixin, Base):
    """Immutable snapshot of scenario inputs, context, and expected behavior."""

    __tablename__ = "scenario_versions"
    __table_args__ = (
        UniqueConstraint(
            "scenario_id",
            "version_number",
            name="uq_scenario_versions_scenario_version",
        ),
        CheckConstraint("version_number >= 1", name="positive_version_number"),
        CheckConstraint("timeout_seconds BETWEEN 1 AND 600", name="valid_timeout_seconds"),
    )

    scenario_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("scenarios.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    business_context: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
    )
    input_payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    expected_outcome: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    expected_tools: Mapped[list[Any] | dict[str, Any] | None] = mapped_column(
        JSONB,
        nullable=True,
    )
    acceptance_criteria: Mapped[list[Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
    )
    mock_state_seed: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
    )
    # None only in versions made before environments were required. They cannot run.
    environment_version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "environment_versions.id",
            name="fk_scenario_versions_environment_version",
            ondelete="RESTRICT",
        ),
        nullable=True,
    )
    timeout_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )

    environment_version: Mapped["EnvironmentVersion | None"] = relationship()
    scenario: Mapped["Scenario"] = relationship(back_populates="versions")
    policy_links: Mapped[list["ScenarioVersionPolicy"]] = relationship(
        back_populates="scenario_version",
        passive_deletes=True,
    )


class ScenarioVersionPolicy(CreatedAtMixin, ImmutableRecordMixin, Base):
    """Immutable binding between a scenario version and an exact policy version."""

    __tablename__ = "scenario_version_policies"
    __table_args__ = (
        PrimaryKeyConstraint(
            "scenario_version_id",
            "policy_version_id",
            name="pk_scenario_version_policies",
        ),
    )

    scenario_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("scenario_versions.id", ondelete="RESTRICT"),
        nullable=False,
    )
    policy_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("policy_versions.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    scenario_version: Mapped["ScenarioVersion"] = relationship(back_populates="policy_links")
    policy_version: Mapped["PolicyVersion"] = relationship()
