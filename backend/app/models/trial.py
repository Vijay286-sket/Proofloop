"""A batch of repeated trials of one agent version on one scenario version."""

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Integer, String
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, CreatedAtMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.agent import AgentVersion
    from app.models.execution import TestRun
    from app.models.release_assessment import ReleaseAssessment
    from app.models.scenario import ScenarioVersion


class TrialBatch(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """The same test, repeated, because an AI agent can behave differently each time."""

    __tablename__ = "trial_batches"
    __table_args__ = (
        CheckConstraint("planned_trials BETWEEN 1 AND 100", name="valid_planned_trials"),
        CheckConstraint("status IN ('running', 'completed', 'stopped')", name="valid_status"),
    )

    agent_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("agent_versions.id", ondelete="RESTRICT"), nullable=False
    )
    scenario_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("scenario_versions.id", ondelete="RESTRICT"), nullable=False
    )
    planned_trials: Mapped[int] = mapped_column(Integer, nullable=False)
    # "stopped" means it ended before every planned trial ran.
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="running")
    release_assessment_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("release_assessments.id", ondelete="RESTRICT"), nullable=True
    )
    triggered_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    agent_version: Mapped["AgentVersion"] = relationship()
    scenario_version: Mapped["ScenarioVersion"] = relationship()
    release_assessment: Mapped["ReleaseAssessment | None"] = relationship()
    runs: Mapped[list["TestRun"]] = relationship(
        order_by="TestRun.trial_number", passive_deletes=True
    )
