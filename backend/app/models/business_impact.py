"""Business impact, evidence provenance, summary, and lifecycle head models."""

import hashlib
import json
import math
import uuid
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Connection,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    event,
    select,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, ORMExecuteState, Session, mapped_column, relationship

from app.models.base import (
    Base,
    CreatedAtMixin,
    ImmutableRecordMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
)

if TYPE_CHECKING:
    from app.models.evaluation import Evaluation, EvaluationResult
    from app.models.execution import ExecutionEvent, TestRun
    from app.models.policy import PolicyVersion
    from app.models.scenario import ScenarioVersion

LEGACY_PLACEHOLDER_SNAPSHOT_HASH = "0" * 64


def canonicalize_snapshot_value(value: Any) -> Any:
    """Recursively normalize values into deterministic JSON-serializable structures.

    Policy for numeric and unsupported values:
    - Non-finite floats (NaN, +/-Inf) and non-finite Decimals raise ValueError.
    - Unsupported object types raise TypeError rather than falling back to
      non-deterministic ``str(obj)`` representations.
    """
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("Non-finite float values are not allowed in impact snapshots.")
        return value
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError("Non-finite Decimal values are not allowed in impact snapshots.")
        return str(value)
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {
            str(k): canonicalize_snapshot_value(v)
            for k, v in sorted(value.items(), key=lambda item: str(item[0]))
        }
    if isinstance(value, (list, tuple)):
        return [canonicalize_snapshot_value(item) for item in value]
    raise TypeError(f"Unsupported value type in impact snapshot: {type(value).__name__}")


def compute_impact_snapshot_hash(payload: dict[str, Any]) -> str:
    """Compute a deterministic SHA-256 hex digest for a canonicalized impact snapshot.

    Note: The hash verifies snapshot consistency (detecting modifications to the
    stored snapshot); it does not prove that external or agent-supplied source
    values are authoritative.
    """
    canonical = canonicalize_snapshot_value(payload)
    encoded = json.dumps(
        canonical,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def is_legacy_placeholder_hash(snapshot_hash: str | None) -> bool:
    """Return True if the hash matches the pre-8A backfill placeholder."""
    return snapshot_hash == LEGACY_PLACEHOLDER_SNAPSHOT_HASH


def _build_impact_hash_payload(impact: "BusinessImpact") -> dict[str, Any]:
    return {
        "test_run_id": impact.test_run_id,
        "evaluation_result_id": impact.evaluation_result_id,
        "policy_version_id": impact.policy_version_id,
        "impact_group_id": impact.impact_group_id,
        "version_number": impact.version_number if impact.version_number is not None else 1,
        "supersedes_id": impact.supersedes_id,
        "impact_category": impact.impact_category or "financial",
        "impact_type": impact.impact_type or "simulated_exposure",
        "transaction_key": impact.transaction_key,
        "impact_status": impact.impact_status or "calculated",
        "calculation_status": impact.calculation_status,
        "exposure_amount": impact.exposure_amount,
        "currency": impact.currency,
        "is_simulated": True if impact.is_simulated is None else impact.is_simulated,
        "severity": impact.severity,
        "recommendation": impact.recommendation,
        "formula_id": impact.formula_id,
        "formula_version": impact.formula_version,
        "formula_inputs": impact.formula_inputs if impact.formula_inputs is not None else {},
        "input_snapshot": impact.input_snapshot if impact.input_snapshot is not None else {},
        "provenance_snapshot": (
            impact.provenance_snapshot if impact.provenance_snapshot is not None else {}
        ),
        "dependency_snapshot": (
            impact.dependency_snapshot if impact.dependency_snapshot is not None else {}
        ),
    }


def validate_business_impact_evidence(
    session: Session,
    evidence: "BusinessImpactEvidence",
    *,
    connection: Connection | None = None,
) -> None:
    """Enforced persistence validation for BusinessImpactEvidence provenance.

    Note:
    - `scenario_version`, `execution_event`, and `evaluation_result` are enforced
      at the database level via same-run composite foreign keys.
    - `policy_version` cannot use a direct same-run composite FK because `TestRun`
      relates to `PolicyVersion` many-to-many via `scenario_version_policies` or
      indirectly via `EvaluationResult`, so this contract validates run association.
    - Uses `connection.execute(...)` (or `session.no_autoflush`) plus `session.new`
      inspection to avoid recursive session flushes.
    - Raw SQL (`connection.execute(text(...))`) bypasses ORM listeners and is
      outside the ORM persistence contract.
    - Existence of a source reference does not imply the value is authoritative.
    """
    from app.models.evaluation import EvaluationResult
    from app.models.execution import TestRun
    from app.models.scenario import ScenarioVersionPolicy

    if evidence.source_type != "policy_version":
        return

    if evidence.policy_version_id is None or evidence.source_id != evidence.policy_version_id:
        raise ValueError("policy_version evidence requires matching policy_version_id.")

    conn = connection or session.connection()

    scenario_version_id: uuid.UUID | None = None
    for obj in session.new:
        if isinstance(obj, TestRun) and obj.id == evidence.test_run_id:
            scenario_version_id = obj.scenario_version_id
            break
    if scenario_version_id is None:
        scenario_version_id = conn.execute(
            select(TestRun.scenario_version_id).where(TestRun.id == evidence.test_run_id)
        ).scalar_one_or_none()
    if scenario_version_id is None:
        raise ValueError(f"TestRun {evidence.test_run_id} does not exist.")

    # Check pending ScenarioVersionPolicy / EvaluationResult in session.new first
    for obj in session.new:
        if (
            isinstance(obj, ScenarioVersionPolicy)
            and obj.scenario_version_id == scenario_version_id
            and obj.policy_version_id == evidence.policy_version_id
        ):
            return
        if (
            isinstance(obj, EvaluationResult)
            and obj.test_run_id == evidence.test_run_id
            and obj.policy_version_id == evidence.policy_version_id
        ):
            return

    scenario_policy_match = conn.execute(
        select(ScenarioVersionPolicy.policy_version_id).where(
            ScenarioVersionPolicy.scenario_version_id == scenario_version_id,
            ScenarioVersionPolicy.policy_version_id == evidence.policy_version_id,
        )
    ).scalar_one_or_none()
    if scenario_policy_match is not None:
        return

    eval_policy_match = conn.execute(
        select(EvaluationResult.policy_version_id).where(
            EvaluationResult.test_run_id == evidence.test_run_id,
            EvaluationResult.policy_version_id == evidence.policy_version_id,
        )
    ).scalar_one_or_none()
    if eval_policy_match is not None:
        return

    raise ValueError(
        "policy_version_id is not associated with the TestRun's ScenarioVersion "
        "or EvaluationResults."
    )


class BusinessImpact(UUIDPrimaryKeyMixin, CreatedAtMixin, ImmutableRecordMixin, Base):
    """Immutable simulated business impact record linked to run, evaluation, and policy."""

    __tablename__ = "business_impacts"
    __table_args__ = (
        ForeignKeyConstraint(
            ["impact_group_id", "supersedes_id"],
            ["business_impacts.impact_group_id", "business_impacts.id"],
            ondelete="RESTRICT",
            name="fk_business_impacts_same_group_supersedes",
        ),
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
        CheckConstraint("version_number >= 1", name="positive_version_number"),
        CheckConstraint(
            "supersedes_id IS NULL OR supersedes_id <> id",
            name="no_self_supersedes",
        ),
        CheckConstraint(
            "impact_category IN ('financial', 'operational', 'compliance')",
            name="valid_impact_category",
        ),
        CheckConstraint(
            "impact_status IN ('calculated', 'unknown', 'not_applicable', 'calculation_error')",
            name="valid_impact_status",
        ),
        CheckConstraint(
            "impact_category = 'financial' OR exposure_amount IS NULL",
            name="exposure_amount_financial_only",
        ),
        CheckConstraint(
            "char_length(snapshot_hash) = 64",
            name="valid_snapshot_hash_length",
        ),
        UniqueConstraint(
            "impact_group_id",
            "version_number",
            name="uq_business_impacts_group_version",
        ),
        UniqueConstraint(
            "impact_group_id",
            "id",
            name="uq_business_impacts_group_id_id",
        ),
        UniqueConstraint(
            "test_run_id",
            "id",
            name="uq_business_impacts_test_run_id_id",
        ),
        Index("ix_business_impacts_run_tx", "test_run_id", "transaction_key"),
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

    # Phase 8A versioning, categorization, and provenance snapshot fields
    impact_group_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
        index=True,
    )
    version_number: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=1,
        server_default="1",
    )
    supersedes_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
    )
    impact_category: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="financial",
        server_default="financial",
        index=True,
    )
    impact_type: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
        default="simulated_exposure",
        server_default="simulated_exposure",
    )
    transaction_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    impact_status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="calculated",
        server_default="calculated",
        index=True,
    )
    severity: Mapped[str | None] = mapped_column(String(32), nullable=True)
    input_snapshot: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )
    provenance_snapshot: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )
    dependency_snapshot: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )
    snapshot_hash: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )

    test_run: Mapped["TestRun"] = relationship()
    evaluation_result: Mapped["EvaluationResult | None"] = relationship()
    policy_version: Mapped["PolicyVersion | None"] = relationship()
    evidence_items: Mapped[list["BusinessImpactEvidence"]] = relationship(
        back_populates="business_impact",
        foreign_keys="BusinessImpactEvidence.business_impact_id",
        passive_deletes=True,
    )


class BusinessImpactEvidence(UUIDPrimaryKeyMixin, CreatedAtMixin, ImmutableRecordMixin, Base):
    """Immutable fact-level evidence provenance for a BusinessImpact record."""

    __tablename__ = "business_impact_evidence"
    __table_args__ = (
        ForeignKeyConstraint(
            ["test_run_id", "business_impact_id"],
            ["business_impacts.test_run_id", "business_impacts.id"],
            ondelete="RESTRICT",
            name="fk_impact_evidence_run_impact",
        ),
        ForeignKeyConstraint(
            ["test_run_id", "execution_event_id"],
            ["execution_events.test_run_id", "execution_events.id"],
            ondelete="RESTRICT",
            name="fk_impact_evidence_run_event",
        ),
        ForeignKeyConstraint(
            ["test_run_id", "evaluation_result_id"],
            ["evaluation_results.test_run_id", "evaluation_results.id"],
            ondelete="RESTRICT",
            name="fk_impact_evidence_run_eval_result",
        ),
        ForeignKeyConstraint(
            ["test_run_id", "scenario_version_id"],
            ["test_runs.id", "test_runs.scenario_version_id"],
            ondelete="RESTRICT",
            name="fk_impact_evidence_run_scenario_ver",
        ),
        CheckConstraint(
            "source_type IN ('scenario_version', 'execution_event', "
            "'evaluation_result', 'policy_version', 'derived')",
            name="valid_source_type",
        ),
        CheckConstraint(
            "fact_role IN ('expected', 'observed', 'authoritative', 'derived')",
            name="valid_fact_role",
        ),
        CheckConstraint(
            "validation_status IN ('verified', 'unverified', 'invalid', 'missing')",
            name="valid_validation_status",
        ),
        CheckConstraint(
            "source_type = 'derived' OR source_id IS NOT NULL",
            name="source_id_required_unless_derived",
        ),
        CheckConstraint(
            "source_type != 'execution_event' OR "
            "(execution_event_id IS NOT NULL AND source_id = execution_event_id)",
            name="consistent_execution_event_source",
        ),
        CheckConstraint(
            "source_type != 'evaluation_result' OR "
            "(evaluation_result_id IS NOT NULL AND source_id = evaluation_result_id)",
            name="consistent_evaluation_result_source",
        ),
        CheckConstraint(
            "source_type != 'scenario_version' OR "
            "(scenario_version_id IS NOT NULL AND source_id = scenario_version_id)",
            name="consistent_scenario_version_source",
        ),
        CheckConstraint(
            "source_type != 'policy_version' OR "
            "(policy_version_id IS NOT NULL AND source_id = policy_version_id)",
            name="consistent_policy_version_source",
        ),
    )

    business_impact_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
        index=True,
    )
    test_run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("test_runs.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    source_type: Mapped[str] = mapped_column(String(32), nullable=False)
    source_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    execution_event_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    evaluation_result_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    scenario_version_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    policy_version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("policy_versions.id", ondelete="RESTRICT"),
        nullable=True,
    )
    fact_name: Mapped[str] = mapped_column(String(128), nullable=False)
    fact_role: Mapped[str] = mapped_column(String(32), nullable=False)
    source_value_snapshot: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
    )
    validation_status: Mapped[str] = mapped_column(String(32), nullable=False)

    business_impact: Mapped["BusinessImpact"] = relationship(
        back_populates="evidence_items",
        foreign_keys=[business_impact_id],
    )
    execution_event: Mapped["ExecutionEvent | None"] = relationship(
        foreign_keys=[execution_event_id],
    )
    evaluation_result: Mapped["EvaluationResult | None"] = relationship(
        foreign_keys=[evaluation_result_id],
    )
    scenario_version: Mapped["ScenarioVersion | None"] = relationship(
        primaryjoin="foreign(BusinessImpactEvidence.scenario_version_id) == ScenarioVersion.id",
        viewonly=True,
    )
    policy_version: Mapped["PolicyVersion | None"] = relationship(
        foreign_keys=[policy_version_id],
    )


class TransactionImpactSummary(UUIDPrimaryKeyMixin, CreatedAtMixin, ImmutableRecordMixin, Base):
    """Immutable versioned summary of impacts for a single transaction within a TestRun."""

    __tablename__ = "transaction_impact_summaries"
    __table_args__ = (
        ForeignKeyConstraint(
            ["test_run_id", "transaction_key", "supersedes_id"],
            [
                "transaction_impact_summaries.test_run_id",
                "transaction_impact_summaries.transaction_key",
                "transaction_impact_summaries.id",
            ],
            ondelete="RESTRICT",
            name="fk_tx_impact_summaries_same_scope_supersedes",
        ),
        UniqueConstraint(
            "test_run_id",
            "transaction_key",
            "version_number",
            name="uq_tx_impact_summaries_run_key_ver",
        ),
        UniqueConstraint(
            "test_run_id",
            "transaction_key",
            "id",
            name="uq_tx_impact_summaries_run_key_id",
        ),
        UniqueConstraint(
            "id",
            "test_run_id",
            "transaction_key",
            name="uq_tx_impact_summaries_id_run_key",
        ),
        CheckConstraint("version_number >= 1", name="positive_version_number"),
        CheckConstraint(
            "supersedes_id IS NULL OR supersedes_id <> id",
            name="no_self_supersedes",
        ),
        CheckConstraint(
            "status IN ('calculated', 'partial', 'unavailable', 'error')",
            name="valid_status",
        ),
    )

    test_run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("test_runs.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    transaction_key: Mapped[str] = mapped_column(String(128), nullable=False)
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    summary_payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    dependency_snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    supersedes_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
    )
    created_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )

    test_run: Mapped["TestRun"] = relationship()


class EvaluationImpactSummary(UUIDPrimaryKeyMixin, CreatedAtMixin, ImmutableRecordMixin, Base):
    """Immutable versioned summary of impacts across an entire Evaluation."""

    __tablename__ = "evaluation_impact_summaries"
    __table_args__ = (
        ForeignKeyConstraint(
            ["evaluation_id", "supersedes_id"],
            ["evaluation_impact_summaries.evaluation_id", "evaluation_impact_summaries.id"],
            ondelete="RESTRICT",
            name="fk_eval_impact_summaries_same_eval_supersedes",
        ),
        UniqueConstraint(
            "evaluation_id",
            "version_number",
            name="uq_eval_impact_summaries_eval_ver",
        ),
        UniqueConstraint(
            "evaluation_id",
            "id",
            name="uq_eval_impact_summaries_eval_id_id",
        ),
        UniqueConstraint(
            "id",
            "evaluation_id",
            name="uq_eval_impact_summaries_id_eval",
        ),
        CheckConstraint("version_number >= 1", name="positive_version_number"),
        CheckConstraint(
            "supersedes_id IS NULL OR supersedes_id <> id",
            name="no_self_supersedes",
        ),
        CheckConstraint(
            "status IN ('calculated', 'partial', 'unavailable', 'error')",
            name="valid_status",
        ),
    )

    evaluation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("evaluations.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    summary_payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    dependency_snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    supersedes_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
    )
    created_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )

    evaluation: Mapped["Evaluation"] = relationship()


class ImpactSummaryHead(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Mutable lifecycle head tracking current vs. stale status without mutating summaries."""

    __tablename__ = "impact_summary_heads"
    __table_args__ = (
        ForeignKeyConstraint(
            ["latest_transaction_summary_id", "scope_id", "scope_key"],
            [
                "transaction_impact_summaries.id",
                "transaction_impact_summaries.test_run_id",
                "transaction_impact_summaries.transaction_key",
            ],
            ondelete="RESTRICT",
            name="fk_impact_heads_tx_summary",
        ),
        ForeignKeyConstraint(
            ["latest_evaluation_summary_id", "scope_id"],
            [
                "evaluation_impact_summaries.id",
                "evaluation_impact_summaries.evaluation_id",
            ],
            ondelete="RESTRICT",
            name="fk_impact_heads_eval_summary",
        ),
        UniqueConstraint(
            "summary_scope",
            "scope_id",
            "scope_key",
            name="uq_impact_summary_heads_scope",
        ),
        CheckConstraint(
            "summary_scope IN ('transaction', 'evaluation')",
            name="valid_summary_scope",
        ),
        CheckConstraint(
            "lifecycle_status IN ('current', 'stale', 'pending', 'failed')",
            name="valid_lifecycle_status",
        ),
        CheckConstraint("dependency_revision >= 1", name="positive_dependency_revision"),
        CheckConstraint(
            "(latest_summary_id IS NULL AND latest_transaction_summary_id IS NULL "
            "AND latest_evaluation_summary_id IS NULL) OR "
            "(summary_scope = 'transaction' AND latest_transaction_summary_id IS NOT NULL "
            "AND latest_evaluation_summary_id IS NULL "
            "AND latest_summary_id = latest_transaction_summary_id) OR "
            "(summary_scope = 'evaluation' AND latest_evaluation_summary_id IS NOT NULL "
            "AND latest_transaction_summary_id IS NULL "
            "AND latest_summary_id = latest_evaluation_summary_id)",
            name="consistent_latest_summary_scope",
        ),
    )

    summary_scope: Mapped[str] = mapped_column(String(32), nullable=False)
    scope_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    scope_key: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    latest_summary_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    latest_transaction_summary_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    latest_evaluation_summary_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    lifecycle_status: Mapped[str] = mapped_column(String(32), nullable=False, default="current")
    dependency_revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1)


@event.listens_for(BusinessImpact, "before_insert")
def _populate_business_impact_snapshot_hash(
    _mapper: Any,
    _connection: Any,
    target: BusinessImpact,
) -> None:
    """Always recompute a canonical SHA-256 snapshot hash for new BusinessImpact records.

    Any caller-supplied snapshot_hash is overwritten so arbitrary or placeholder hashes
    cannot be injected through ORM persistence.
    """
    if target.impact_group_id is None:
        target.impact_group_id = uuid.uuid4()
    target.snapshot_hash = compute_impact_snapshot_hash(_build_impact_hash_payload(target))


@event.listens_for(Session, "before_flush")
def _enforce_evidence_policy_provenance_on_flush(
    session: Session,
    _flush_context: Any,
    _instances: Any,
) -> None:
    """Automatically validate policy_version BusinessImpactEvidence before ORM flush."""
    for obj in session.new:
        if isinstance(obj, BusinessImpactEvidence) and obj.source_type == "policy_version":
            validate_business_impact_evidence(session, obj)


@event.listens_for(Session, "do_orm_execute")
def _prohibit_bulk_orm_inserts_for_impact_models(orm_execute_state: ORMExecuteState) -> None:
    """Prohibit bulk ORM inserts that would bypass per-instance validation or hashing."""
    if not orm_execute_state.is_insert:
        return
    for mapper in orm_execute_state.all_mappers:
        if mapper.class_ in (BusinessImpact, BusinessImpactEvidence):
            raise ValueError(
                f"Bulk ORM inserts are prohibited for {mapper.class_.__name__}; "
                "use Session.add() so persistence integrity hooks are enforced."
            )


def _sync_summary_head_typed_refs(
    _mapper: Any,
    _connection: Any,
    target: ImpactSummaryHead,
) -> None:
    """Keep typed summary FK columns synchronized with latest_summary_id and summary_scope."""
    if target.latest_summary_id is None:
        target.latest_transaction_summary_id = None
        target.latest_evaluation_summary_id = None
    elif target.summary_scope == "transaction":
        target.latest_transaction_summary_id = target.latest_summary_id
        target.latest_evaluation_summary_id = None
    elif target.summary_scope == "evaluation":
        target.latest_evaluation_summary_id = target.latest_summary_id
        target.latest_transaction_summary_id = None


event.listen(ImpactSummaryHead, "before_insert", _sync_summary_head_typed_refs)
event.listen(ImpactSummaryHead, "before_update", _sync_summary_head_typed_refs)
