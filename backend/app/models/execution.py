"""Test run and ordered execution trace event models."""

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, CreatedAtMixin, ImmutableRecordMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.agent import AgentVersion
    from app.models.scenario import ScenarioVersion


class TestRun(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Single controlled execution of an agent version on a scenario version."""

    __test__ = False
    __tablename__ = "test_runs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'running', 'completed', 'failed', 'timed_out')",
            name="valid_status",
        ),
        UniqueConstraint("agent_version_id", "id", name="uq_test_runs_agent_version_id_id"),
        UniqueConstraint(
            "id",
            "scenario_version_id",
            name="uq_test_runs_id_scenario_version_id",
        ),
        UniqueConstraint("batch_id", "trial_number", name="uq_test_runs_batch_trial"),
        CheckConstraint(
            "(batch_id IS NULL) = (trial_number IS NULL)", name="trial_number_with_batch"
        ),
        Index("ix_test_runs_agent_version_created", "agent_version_id", "created_at"),
        Index("ix_test_runs_scenario_version_created", "scenario_version_id", "created_at"),
    )

    agent_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("agent_versions.id", ondelete="RESTRICT"),
        nullable=False,
    )
    scenario_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("scenario_versions.id", ondelete="RESTRICT"),
        nullable=False,
    )
    triggered_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending", index=True)
    output_payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    error_summary: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    execution_metadata: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
    )
    batch_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("trial_batches.id", ondelete="RESTRICT"),
        nullable=True,
    )
    trial_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # The state of the world when the run ended. None means it was not recorded.
    final_state: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB(none_as_null=True), nullable=True
    )
    # Why the run says nothing about the agent, such as a model provider outage.
    invalid_reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    agent_version: Mapped["AgentVersion"] = relationship()
    scenario_version: Mapped["ScenarioVersion"] = relationship()
    events: Mapped[list["ExecutionEvent"]] = relationship(
        back_populates="test_run",
        passive_deletes=True,
    )


class ExecutionEvent(UUIDPrimaryKeyMixin, CreatedAtMixin, ImmutableRecordMixin, Base):
    """Immutable, ordered trace event observed during a test run."""

    __tablename__ = "execution_events"
    __table_args__ = (
        UniqueConstraint("test_run_id", "sequence_no", name="uq_execution_events_test_run_seq"),
        UniqueConstraint("test_run_id", "id", name="uq_execution_events_test_run_id_id"),
        CheckConstraint("sequence_no >= 1", name="positive_sequence_no"),
        Index("ix_execution_events_run_type", "test_run_id", "event_type"),
    )

    test_run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("test_runs.id", ondelete="RESTRICT"),
        nullable=False,
    )
    sequence_no: Mapped[int] = mapped_column(Integer, nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    source_framework: Mapped[str] = mapped_column(String(32), nullable=False)
    actor: Mapped[str | None] = mapped_column(String(100), nullable=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    test_run: Mapped["TestRun"] = relationship(back_populates="events")
