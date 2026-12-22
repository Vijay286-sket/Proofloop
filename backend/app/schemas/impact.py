"""Pydantic request and response schemas for Business Impact APIs (Phase 8F)."""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict


class BusinessImpactEvidenceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    business_impact_id: uuid.UUID
    test_run_id: uuid.UUID
    source_type: str
    source_id: uuid.UUID | None
    fact_name: str
    fact_role: str
    source_value_snapshot: dict[str, Any]
    validation_status: str
    created_at: datetime


class BusinessImpactResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    test_run_id: uuid.UUID
    evaluation_result_id: uuid.UUID | None
    policy_version_id: uuid.UUID | None
    impact_group_id: uuid.UUID
    version_number: int
    supersedes_id: uuid.UUID | None
    impact_category: str
    impact_type: str
    transaction_key: str | None
    impact_status: str
    calculation_status: str
    exposure_amount: Decimal | None
    currency: str | None
    is_simulated: bool
    severity: str | None
    formula_id: str
    formula_version: str
    formula_inputs: dict[str, Any]
    input_snapshot: dict[str, Any]
    provenance_snapshot: dict[str, Any]
    dependency_snapshot: dict[str, Any]
    snapshot_hash: str
    recommendation: str
    created_at: datetime
    evidence_items: list[BusinessImpactEvidenceResponse] = []


class BusinessImpactListResponse(BaseModel):
    items: list[BusinessImpactResponse]
    total: int
    limit: int
    offset: int


class ImpactCalculationBatchResponse(BaseModel):
    evaluation_id: uuid.UUID
    items: list[BusinessImpactResponse]


class TransactionImpactSummaryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    test_run_id: uuid.UUID
    transaction_key: str
    version_number: int
    status: str
    lifecycle_status: str | None = None
    summary_payload: dict[str, Any]
    dependency_snapshot: dict[str, Any]
    supersedes_id: uuid.UUID | None
    created_by: uuid.UUID
    created_at: datetime


class EvaluationImpactSummaryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    evaluation_id: uuid.UUID
    version_number: int
    status: str
    lifecycle_status: str | None = None
    summary_payload: dict[str, Any]
    dependency_snapshot: dict[str, Any]
    supersedes_id: uuid.UUID | None
    created_by: uuid.UUID
    created_at: datetime
