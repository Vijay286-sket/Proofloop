"""Pydantic validation for impact rules embedded in PolicyVersion.rule_config."""

import re
from collections.abc import Sequence
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from app.impact.contracts import EvidenceValidationResult
from app.models.policy import PolicyVersion

_PATH_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_.]*$")
_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")

ImpactRuleType = Literal[
    "financial_exposure",
    "duplicate_transaction",
    "operational_rework",
    "compliance_violation",
]

SeverityLevel = Literal["low", "medium", "high", "critical"]

SUPPORTED_IMPACT_FORMULAS: dict[tuple[str, str], ImpactRuleType] = {
    ("FIN-EXCESS-PO", "1.0"): "financial_exposure",
    ("FIN-DUPLICATE-TX", "1.0"): "duplicate_transaction",
    ("OPS-REWORK-TIME", "1.0"): "operational_rework",
    ("COMP-POLICY-VIOLATION", "1.0"): "compliance_violation",
}


class SeverityBand(BaseModel):
    """Threshold-to-severity band for deterministic impact severity classification."""

    model_config = ConfigDict(frozen=True)

    min_value: Decimal = Field(ge=Decimal("0"))
    severity: SeverityLevel

    @field_validator("min_value")
    @classmethod
    def _ensure_finite(cls, value: Decimal) -> Decimal:
        if not value.is_finite():
            raise ValueError("min_value must be finite.")
        return value


class ImpactRuleConfig(BaseModel):
    """Validated impact rule specification extracted from PolicyVersion.rule_config."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    rule_id: str = Field(min_length=1, max_length=64)
    rule_type: ImpactRuleType
    formula_id: str = Field(min_length=1, max_length=64)
    formula_version: str = Field(min_length=1, max_length=32)
    required_inputs: list[str] = Field(min_length=1)
    currency: str | None = None
    thresholds: dict[str, Decimal] = Field(default_factory=dict)
    severity_bands: list[SeverityBand] = Field(default_factory=list)
    default_severity: SeverityLevel = "medium"
    average_minutes: Decimal | None = None
    hourly_rate: Decimal | None = None
    rework_task_key: str | None = None

    @field_validator("required_inputs")
    @classmethod
    def _validate_input_paths(cls, paths: list[str]) -> list[str]:
        for path in paths:
            if not _PATH_RE.match(path):
                raise ValueError(f"Invalid input path '{path}'.")
        return paths

    @field_validator("currency")
    @classmethod
    def _validate_currency(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not _CURRENCY_RE.match(value):
            raise ValueError(f"Invalid ISO currency code '{value}'.")
        return value

    @field_validator("thresholds")
    @classmethod
    def _validate_thresholds(cls, value: dict[str, Decimal]) -> dict[str, Decimal]:
        for key, amount in value.items():
            if not amount.is_finite() or amount < Decimal("0"):
                raise ValueError(f"Threshold '{key}' must be a finite non-negative Decimal.")
        return value

    @field_validator("average_minutes", "hourly_rate")
    @classmethod
    def _validate_non_negative_decimal(cls, value: Decimal | None) -> Decimal | None:
        if value is None:
            return None
        if not value.is_finite() or value < Decimal("0"):
            raise ValueError("Numeric operational parameter must be finite and non-negative.")
        return value

    @model_validator(mode="after")
    def _validate_formula_and_rule_type(self) -> "ImpactRuleConfig":
        expected_type = SUPPORTED_IMPACT_FORMULAS.get((self.formula_id, self.formula_version))
        if expected_type is None:
            raise ValueError(
                f"Unsupported impact formula '{self.formula_id}' v{self.formula_version}."
            )
        # duplicate_transaction formula may be under financial_exposure or duplicate_transaction
        if not (
            expected_type == self.rule_type
            or (expected_type == "duplicate_transaction" and self.rule_type == "financial_exposure")
        ):
            raise ValueError(
                f"Formula '{self.formula_id}' does not match rule_type '{self.rule_type}'."
            )
        if self.rule_type == "operational_rework":
            if self.average_minutes is None or self.average_minutes <= Decimal("0"):
                raise ValueError("operational_rework rule requires average_minutes > 0.")
        return self


def extract_impact_rules(
    policy_version: PolicyVersion,
) -> tuple[list[ImpactRuleConfig], EvidenceValidationResult]:
    """Extract and validate impact rules from a PolicyVersion."""
    cfg = policy_version.rule_config if isinstance(policy_version.rule_config, dict) else {}
    raw_rules: list[Any] = []
    if "impact_rules" in cfg:
        if not isinstance(cfg["impact_rules"], list):
            return (
                [],
                EvidenceValidationResult(
                    is_valid=False,
                    errors=[f"PolicyVersion {policy_version.id}: 'impact_rules' must be a list."],
                ),
            )
        raw_rules = cfg["impact_rules"]
    elif "impact_rule" in cfg:
        if not isinstance(cfg["impact_rule"], dict):
            return (
                [],
                EvidenceValidationResult(
                    is_valid=False,
                    errors=[f"PolicyVersion {policy_version.id}: 'impact_rule' must be an object."],
                ),
            )
        raw_rules = [cfg["impact_rule"]]
    else:
        # Standard deterministic/hybrid evaluation policy with no impact rules.
        return ([], EvidenceValidationResult(is_valid=True))

    parsed: list[ImpactRuleConfig] = []
    errors: list[str] = []
    seen_ids: set[str] = set()
    for idx, item in enumerate(raw_rules):
        try:
            rule = ImpactRuleConfig.model_validate(item)
        except ValidationError as exc:
            errors.append(
                f"PolicyVersion {policy_version.id} rule[{idx}] invalid: {exc.errors()[0]['msg']}"
            )
            continue
        if rule.rule_id in seen_ids:
            errors.append(f"PolicyVersion {policy_version.id}: duplicate rule_id '{rule.rule_id}'.")
            continue
        seen_ids.add(rule.rule_id)
        parsed.append(rule)

    return (parsed, EvidenceValidationResult(is_valid=len(errors) == 0, errors=errors))


def validate_policy_impact_rules(
    policy_versions: Sequence[PolicyVersion],
) -> tuple[list[tuple[PolicyVersion, ImpactRuleConfig]], EvidenceValidationResult]:
    """Validate impact rules across all PolicyVersions, rejecting duplicate rule IDs globally."""
    collected: list[tuple[PolicyVersion, ImpactRuleConfig]] = []
    errors: list[str] = []
    global_rule_ids: set[str] = set()

    for pv in policy_versions:
        rules, res = extract_impact_rules(pv)
        errors.extend(res.errors)
        for rule in rules:
            if rule.rule_id in global_rule_ids:
                errors.append(f"Duplicate impact rule_id '{rule.rule_id}' across policy versions.")
                continue
            global_rule_ids.add(rule.rule_id)
            collected.append((pv, rule))

    return (collected, EvidenceValidationResult(is_valid=len(errors) == 0, errors=errors))
