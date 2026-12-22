"""Release assessment and evaluation provenance link models."""

import uuid
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    PrimaryKeyConstraint,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, CreatedAtMixin, ImmutableRecordMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.agent import AgentVersion
    from app.models.evaluation import Evaluation


class ReleaseAssessment(UUIDPrimaryKeyMixin, CreatedAtMixin, ImmutableRecordMixin, Base):
    """Immutable evidence-backed release recommendation for an agent version."""

    __tablename__ = "release_assessments"
    __table_args__ = (
        CheckConstraint(
            "status IN ('ready', 'ready_with_conditions', "
            "'not_recommended', 'insufficient_evidence')",
            name="valid_release_status",
        ),
        CheckConstraint("version_number >= 1", name="positive_version_number"),
        UniqueConstraint(
            "agent_version_id",
            "id",
            name="uq_release_assessments_agent_version_id_id",
        ),
        UniqueConstraint(
            "agent_version_id",
            "version_number",
            name="uq_release_assessments_agent_ver_version",
        ),
    )

    agent_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("agent_versions.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    version_number: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=1,
        server_default="1",
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    thresholds_config: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    summary: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    conditions: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    rationale: Mapped[str] = mapped_column(Text, nullable=False)
    assessed_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )

    agent_version: Mapped["AgentVersion"] = relationship()
    evaluation_links: Mapped[list["ReleaseAssessmentEvaluation"]] = relationship(
        back_populates="release_assessment",
        passive_deletes=True,
    )


class ReleaseAssessmentEvaluation(CreatedAtMixin, ImmutableRecordMixin, Base):
    """Immutable binding enforcing that linked evaluations belong to the assessed agent version."""

    __tablename__ = "release_assessment_evaluations"
    __table_args__ = (
        PrimaryKeyConstraint(
            "release_assessment_id",
            "evaluation_id",
            name="pk_release_assessment_evaluations",
        ),
        ForeignKeyConstraint(
            ["agent_version_id", "release_assessment_id"],
            ["release_assessments.agent_version_id", "release_assessments.id"],
            ondelete="RESTRICT",
            name="fk_rel_eval_agent_ver_assessment",
        ),
        ForeignKeyConstraint(
            ["agent_version_id", "evaluation_id"],
            ["evaluations.agent_version_id", "evaluations.id"],
            ondelete="RESTRICT",
            name="fk_rel_eval_agent_ver_evaluation",
        ),
    )

    agent_version_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    release_assessment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    evaluation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
        index=True,
    )

    release_assessment: Mapped["ReleaseAssessment"] = relationship(
        back_populates="evaluation_links",
        foreign_keys=[release_assessment_id],
    )
    evaluation: Mapped["Evaluation"] = relationship(
        foreign_keys=[evaluation_id],
    )
