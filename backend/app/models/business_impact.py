"""Simulated business impact and financial exposure model."""

import uuid
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, Numeric, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, CreatedAtMixin, ImmutableRecordMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.evaluation import EvaluationResult
    from app.models.execution import TestRun
    from app.models.policy import PolicyVersion


class BusinessImpact(UUIDPrimaryKeyMixin, CreatedAtMixin, ImmutableRecordMixin, Base):
    """Immutable simulated financial exposure linked to run, evaluation, and policy."""

    __tablename__ = "business_impacts"
    __table_args__ = (
        CheckConstraint(
            "calculation_status IN ('calculated', 'unavailable')",
            name="valid_calculation_status",
        ),
        CheckConstraint("is_simulated = true", name="mvp_simulated_only"),
        CheckConstraint(
            "(calculation_status = 'unavailable' AND exposure_amount IS NULL) OR "
            "(calculation_status = 'calculated' AND exposure_amount IS NOT NULL "
            "AND exposure_amount >= 0 AND currency IS NOT NULL)",
            name="consistent_exposure_amount",
        ),
    )

    test_run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("test_runs.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    evaluation_result_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("evaluation_results.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    policy_version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("policy_versions.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    calculation_status: Mapped[str] = mapped_column(String(32), nullable=False)
    exposure_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    is_simulated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    formula_id: Mapped[str] = mapped_column(String(64), nullable=False)
    formula_version: Mapped[str] = mapped_column(String(32), nullable=False)
    formula_inputs: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
    )
    recommendation: Mapped[str] = mapped_column(Text, nullable=False)

    test_run: Mapped["TestRun"] = relationship()
    evaluation_result: Mapped["EvaluationResult | None"] = relationship()
    policy_version: Mapped["PolicyVersion | None"] = relationship()
