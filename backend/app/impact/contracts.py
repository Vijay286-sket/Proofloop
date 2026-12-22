"""Typed contracts for evidence resolution, rule validation, and impact calculation."""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

SourceClassification = Literal[
    "authoritative",
    "validated_tool_result",
    "scenario_provided",
    "agent_generated",
    "derived",
]

FactRole = Literal["expected", "observed", "authoritative", "derived"]
ValidationStatus = Literal["verified", "unverified", "invalid", "missing"]
EvidenceSourceType = Literal[
    "scenario_version",
    "execution_event",
    "evaluation_result",
    "policy_version",
    "derived",
]

ImpactCategory = Literal["financial", "operational", "compliance"]
ImpactStatus = Literal["calculated", "unknown", "not_applicable", "calculation_error"]
AggregateCalculationStatus = Literal[
    "completed",
    "partially_completed",
    "failed",
    "not_applicable",
]


class EvidenceReference(BaseModel):
    """Reference to an immutable source artifact supporting a resolved fact or calculation."""

    model_config = ConfigDict(frozen=True)

    source_type: EvidenceSourceType
    source_id: uuid.UUID | None = None
    source_classification: SourceClassification
    fact_role: FactRole
    validation_status: ValidationStatus
    source_value_snapshot: dict[str, Any] = Field(default_factory=dict)


class ResolvedFact(BaseModel):
    """A single normalized business fact resolved from execution/scenario evidence."""

    model_config = ConfigDict(frozen=True)

    fact_name: str
    transaction_key: str | None = None
    value: Any = None
    currency: str | None = None
    source_type: EvidenceSourceType
    source_id: uuid.UUID | None = None
    source_classification: SourceClassification
    fact_role: FactRole
    validation_status: ValidationStatus
    resolution_explanation: str
    reference: EvidenceReference


class EvidenceConflict(BaseModel):
    """Unresolved disagreement between two sources for the same business fact."""

    model_config = ConfigDict(frozen=True)

    fact_name: str
    transaction_key: str | None = None
    conflicting_values: list[dict[str, Any]] = Field(default_factory=list)
    references: list[EvidenceReference] = Field(default_factory=list)
    explanation: str


class TransactionEvidenceBundle(BaseModel):
    """Normalized, immutable evidence bundle for a single transaction key."""

    model_config = ConfigDict(frozen=True)

    transaction_key: str
    facts: dict[str, ResolvedFact] = Field(default_factory=dict)
    conflicts: list[EvidenceConflict] = Field(default_factory=list)


class EvidenceResolutionResult(BaseModel):
    """Complete evidence resolution output for a TestRun (and optional Evaluation)."""

    model_config = ConfigDict(frozen=True)

    test_run_id: uuid.UUID
    scenario_version_id: uuid.UUID
    evaluation_id: uuid.UUID | None = None
    resolved_at: datetime
    transactions: dict[str, TransactionEvidenceBundle] = Field(default_factory=dict)
    global_facts: dict[str, ResolvedFact] = Field(default_factory=dict)
    conflicts: list[EvidenceConflict] = Field(default_factory=list)
    validation_errors: list[str] = Field(default_factory=list)


class EvidenceValidationResult(BaseModel):
    """Validation outcome for evidence resolution or impact policy rules."""

    model_config = ConfigDict(frozen=True)

    is_valid: bool
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class ImpactCalculationOutput(BaseModel):
    """Deterministic output from a single impact calculator invocation."""

    model_config = ConfigDict(frozen=True)

    impact_group_id: uuid.UUID | None = None
    impact_category: ImpactCategory
    impact_type: str
    transaction_key: str | None = None
    impact_status: ImpactStatus
    calculation_status: Literal["calculated", "unavailable"]
    exposure_amount: Decimal | None = None
    currency: str | None = None
    severity: str | None = None
    policy_version_id: uuid.UUID | None = None
    evaluation_result_id: uuid.UUID | None = None
    formula_id: str
    formula_version: str
    formula_inputs: dict[str, Any] = Field(default_factory=dict)
    input_snapshot: dict[str, Any] = Field(default_factory=dict)
    provenance_snapshot: dict[str, Any] = Field(default_factory=dict)
    dependency_snapshot: dict[str, Any] = Field(default_factory=dict)
    evidence_items: list[tuple[str, EvidenceReference]] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    recommendation: str
    rework_minutes: Decimal | None = None
    labour_cost: Decimal | None = None
    labour_currency: str | None = None
    rework_tasks: list[str] = Field(default_factory=list)
    violation_count: int | None = None
    violated_policy_ids: list[str] = Field(default_factory=list)


class ImpactDispatchResult(BaseModel):
    """Aggregated result of running all applicable impact calculators for a run/evaluation."""

    model_config = ConfigDict(frozen=True)

    aggregate_status: AggregateCalculationStatus
    calculations: list[ImpactCalculationOutput] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
