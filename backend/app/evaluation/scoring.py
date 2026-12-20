"""Transparent deterministic scoring and overall evaluation status calculation."""

from dataclasses import dataclass
from typing import Literal

from app.evaluation.contracts import CriterionEvaluation

OverallEvaluationStatus = Literal["passed", "failed", "error"]


@dataclass(frozen=True, slots=True)
class EvaluationScoreSummary:
    """Deterministic score and breakdown derived from CriterionEvaluations."""

    overall_status: OverallEvaluationStatus
    score: float | None
    total_criteria: int
    evaluable_criteria: int
    passed_criteria: int
    failed_criteria: int
    unevaluable_criteria: int
    mandatory_failed_count: int
    advisory_failed_count: int
    has_mandatory_failures: bool


def compute_score_summary(
    results: list[CriterionEvaluation],
    *,
    run_status: str,
) -> EvaluationScoreSummary:
    """Compute transparent deterministic score excluding unevaluable criteria from denominator."""
    total = len(results)
    evaluable = [r for r in results if r.evaluable]
    passed = [r for r in evaluable if r.outcome == "pass"]
    failed = [r for r in evaluable if r.outcome == "fail"]
    unevaluable = [r for r in results if not r.evaluable]

    mandatory_failed = [r for r in failed if r.is_mandatory]
    advisory_failed = [r for r in failed if not r.is_mandatory]

    score: float | None = (
        round((len(passed) / len(evaluable)) * 100.0, 2) if len(evaluable) > 0 else None
    )

    has_mandatory_failures = len(mandatory_failed) > 0
    if run_status in ("failed", "timed_out") or has_mandatory_failures:
        overall_status: OverallEvaluationStatus = "failed"
    elif len(evaluable) == 0:
        overall_status = "error"
    else:
        overall_status = "passed"

    return EvaluationScoreSummary(
        overall_status=overall_status,
        score=score,
        total_criteria=total,
        evaluable_criteria=len(evaluable),
        passed_criteria=len(passed),
        failed_criteria=len(failed),
        unevaluable_criteria=len(unevaluable),
        mandatory_failed_count=len(mandatory_failed),
        advisory_failed_count=len(advisory_failed),
        has_mandatory_failures=has_mandatory_failures,
    )
