"""Evaluation pass, criterion result, and same-run evidence link models."""

import uuid
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    PrimaryKeyConstraint,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, CreatedAtMixin, ImmutableRecordMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.execution import ExecutionEvent, TestRun
    from app.models.policy import PolicyVersion


class Evaluation(UUIDPrimaryKeyMixin, CreatedAtMixin, ImmutableRecordMixin, Base):
    """Immutable evaluation pass over a specific test run and agent version."""

    __tablename__ = "evaluations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["agent_version_id", "test_run_id"],
            ["test_runs.agent_version_id", "test_runs.id"],
            ondelete="RESTRICT",
            name="fk_evaluations_agent_ver_run",
        ),
        UniqueConstraint("test_run_id", "id", name="uq_evaluations_test_run_id_id"),
        UniqueConstraint("agent_version_id", "id", name="uq_evaluations_agent_version_id_id"),
        CheckConstraint(
            "overall_status IN ('passed', 'failed', 'error')",
            name="valid_overall_status",
        ),
    )

    test_run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("test_runs.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    agent_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("agent_versions.id", ondelete="RESTRICT"),
        nullable=False,
    )
    evaluator_version: Mapped[str] = mapped_column(String(64), nullable=False)
    overall_status: Mapped[str] = mapped_column(String(32), nullable=False)
    llm_used: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    llm_config: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)

    test_run: Mapped["TestRun"] = relationship(foreign_keys=[test_run_id])
    results: Mapped[list["EvaluationResult"]] = relationship(
        back_populates="evaluation",
        passive_deletes=True,
    )


class EvaluationResult(UUIDPrimaryKeyMixin, CreatedAtMixin, ImmutableRecordMixin, Base):
    """Immutable per-criterion outcome linked to policy version and run evidence."""

    __tablename__ = "evaluation_results"
    __table_args__ = (
        ForeignKeyConstraint(
            ["test_run_id", "evaluation_id"],
            ["evaluations.test_run_id", "evaluations.id"],
            ondelete="RESTRICT",
            name="fk_evaluation_results_run_eval",
        ),
        UniqueConstraint("test_run_id", "id", name="uq_evaluation_results_test_run_id_id"),
        UniqueConstraint(
            "evaluation_id",
            "criterion_code",
            name="uq_evaluation_results_eval_criterion",
        ),
        CheckConstraint(
            "evaluation_method IN ('deterministic', 'llm_assisted')",
            name="valid_evaluation_method",
        ),
        CheckConstraint(
            "outcome IN ('pass', 'fail', 'error', 'not_applicable')",
            name="valid_outcome",
        ),
        Index("ix_evaluation_results_eval_outcome", "evaluation_id", "outcome"),
    )

    evaluation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    test_run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    policy_version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("policy_versions.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    criterion_code: Mapped[str] = mapped_column(String(64), nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False)
    evaluation_method: Mapped[str] = mapped_column(String(32), nullable=False)
    outcome: Mapped[str] = mapped_column(String(32), nullable=False)
    is_mandatory: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    details: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)

    evaluation: Mapped["Evaluation"] = relationship(
        back_populates="results",
        foreign_keys=[evaluation_id],
    )
    policy_version: Mapped["PolicyVersion | None"] = relationship()
    evidence_links: Mapped[list["EvaluationResultEvidence"]] = relationship(
        back_populates="evaluation_result",
        passive_deletes=True,
    )


class EvaluationResultEvidence(CreatedAtMixin, ImmutableRecordMixin, Base):
    """Immutable evidence link enforcing that event and result share the same test_run_id."""

    __tablename__ = "evaluation_result_evidence"
    __table_args__ = (
        PrimaryKeyConstraint(
            "evaluation_result_id",
            "execution_event_id",
            name="pk_evaluation_result_evidence",
        ),
        ForeignKeyConstraint(
            ["test_run_id", "evaluation_result_id"],
            ["evaluation_results.test_run_id", "evaluation_results.id"],
            ondelete="RESTRICT",
            name="fk_eval_evidence_run_result",
        ),
        ForeignKeyConstraint(
            ["test_run_id", "execution_event_id"],
            ["execution_events.test_run_id", "execution_events.id"],
            ondelete="RESTRICT",
            name="fk_eval_evidence_run_event",
        ),
        CheckConstraint(
            "evidence_role IN ('primary', 'supporting', 'contradicting')",
            name="valid_evidence_role",
        ),
    )

    test_run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    evaluation_result_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    execution_event_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
        index=True,
    )
    evidence_role: Mapped[str] = mapped_column(String(32), nullable=False, default="primary")
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    evaluation_result: Mapped["EvaluationResult"] = relationship(
        back_populates="evidence_links",
        foreign_keys=[evaluation_result_id],
    )
    execution_event: Mapped["ExecutionEvent"] = relationship(
        foreign_keys=[execution_event_id],
    )
