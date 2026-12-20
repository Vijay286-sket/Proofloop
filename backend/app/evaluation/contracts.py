"""Normalized evaluation contracts and base evaluator interface."""

import hashlib
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Literal

from app.models.execution import ExecutionEvent, TestRun
from app.models.policy import PolicyVersion
from app.models.scenario import ScenarioVersion

DbOutcome = Literal["pass", "fail", "error", "not_applicable"]
ResultStatus = Literal["passed", "failed", "unevaluable"]
SeverityLabel = Literal["mandatory", "advisory"]

EVALUATOR_VERSION = "deterministic-v1.0.0"


@dataclass(frozen=True, slots=True)
class EvaluationContext:
    """Immutable inputs loaded for evaluating a single terminal TestRun."""

    test_run: TestRun
    scenario_version: ScenarioVersion
    events: tuple[ExecutionEvent, ...]
    policy_versions: tuple[PolicyVersion, ...]


@dataclass(frozen=True, slots=True)
class CriterionEvaluation:
    """Normalized result produced by an evaluator before database persistence."""

    criterion_code: str
    category: str
    outcome: DbOutcome
    status_label: ResultStatus
    evaluable: bool
    is_mandatory: bool
    severity: SeverityLabel
    expected_value: Any
    actual_value: Any
    explanation: str
    policy_version_id: uuid.UUID | None = None
    evidence_event_ids: tuple[uuid.UUID, ...] = ()
    details: dict[str, Any] = field(default_factory=dict)


class BaseEvaluator(ABC):
    """Common evaluator interface (allows future semantic evaluators alongside deterministic)."""

    @abstractmethod
    def evaluate(self, context: EvaluationContext) -> list[CriterionEvaluation]:
        """Evaluate the given execution context and return normalized criterion results."""


def build_safe_criterion_code(
    prefix: str,
    raw_identifier: str,
    *,
    suffix: str = "",
    max_length: int = 64,
) -> str:
    """Build a deterministic, collision-resistant criterion_code within max_length."""
    readable = "".join(ch if ch.isalnum() else "_" for ch in raw_identifier.upper()).strip("_")
    if not readable:
        readable = "ITEM"

    candidate = f"{prefix}{readable}{suffix}"
    # Only unchanged identifiers (including exact case) omit the disambiguating hash.
    lossless = raw_identifier == readable
    if lossless and len(candidate) <= max_length:
        return candidate

    digest = hashlib.sha256(raw_identifier.encode("utf-8")).hexdigest()[:8].upper()
    overhead = len(prefix) + len(suffix) + 1 + len(digest)
    available = max(1, max_length - overhead)
    truncated = readable[:available].rstrip("_") or "X"
    return f"{prefix}{truncated}{suffix}_{digest}"[:max_length]
