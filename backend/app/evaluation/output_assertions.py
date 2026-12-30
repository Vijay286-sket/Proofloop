"""Deterministic JSON-path output assertion evaluator."""

import math
import re
from typing import Any

from app.evaluation.contracts import BaseEvaluator, CriterionEvaluation, EvaluationContext

_MISSING = object()
# Judged by WorldCheckEvaluator.
OTHER_CHECK_TYPES = frozenset(
    {"state_assertion", "required_before", "report_matches_state", "semantic_judgement"}
)
_SAFE_SEGMENT_PATTERN = re.compile(r"^[a-zA-Z0-9_-]+$")


def resolve_json_path(payload: dict[str, Any] | None, path: str) -> tuple[bool, Any]:
    """Safely resolve a dot-separated JSON path without eval/exec.

    Returns (found, value), distinguishing missing keys from explicit null (None).
    """
    if payload is None or not isinstance(payload, dict):
        return False, _MISSING

    if not path or not path.strip():
        raise ValueError("Path must be a non-empty dot-separated string.")

    segments = path.split(".")
    current: Any = payload
    for seg in segments:
        if not seg or not _SAFE_SEGMENT_PATTERN.match(seg):
            raise ValueError(f"Invalid path segment '{seg}' in '{path}'.")
        if not isinstance(current, dict) or seg not in current:
            return False, _MISSING
        current = current[seg]
    return True, current


def evaluate_operator(
    *,
    operator: str,
    found: bool,
    actual: Any,
    expected: Any,
) -> tuple[bool | None, str]:
    """Evaluate a single deterministic operator.

    Returns (passed: bool | None, reason: str). None means unevaluable.
    """
    if operator == "exists":
        return (found, "Field exists in output." if found else "Expected field is missing.")
    if operator == "not_exists":
        return (
            not found,
            "Field is absent as expected." if not found else "Field unexpectedly exists.",
        )

    if not found:
        return False, "Expected field is missing from output_payload."

    if operator == "equals":
        if type(actual) is bool or type(expected) is bool:
            ok = type(actual) is type(expected) and actual == expected
        else:
            ok = actual == expected
        return ok, "Output matches expected value." if ok else "Output does not match expected."

    if operator == "not_equals":
        if type(actual) is bool or type(expected) is bool:
            ok = not (type(actual) is type(expected) and actual == expected)
        else:
            ok = actual != expected
        return ok, (
            "Output differs from excluded value." if ok else "Output equals excluded value."
        )

    if operator in (
        "greater_than",
        "greater_than_or_equal",
        "less_than",
        "less_than_or_equal",
    ):
        if (
            isinstance(actual, bool)
            or not isinstance(actual, (int, float))
            or not math.isfinite(actual)
        ):
            return None, f"Actual value of type '{type(actual).__name__}' is not numeric."
        if (
            isinstance(expected, bool)
            or not isinstance(expected, (int, float))
            or not math.isfinite(expected)
        ):
            return None, f"Expected value of type '{type(expected).__name__}' is not numeric."

        if operator == "greater_than":
            ok = actual > expected
        elif operator == "greater_than_or_equal":
            ok = actual >= expected
        elif operator == "less_than":
            ok = actual < expected
        else:
            ok = actual <= expected
        return ok, "Numeric comparison passed." if ok else "Numeric comparison failed."

    if operator == "contains":
        if isinstance(actual, str):
            if not isinstance(expected, str):
                return None, "Cannot check non-string membership inside a string."
            ok = expected in actual
            return ok, "Substring found." if ok else "Substring not found."
        if isinstance(actual, (list, dict)):
            ok = expected in actual
            return ok, "Element found." if ok else "Element not found."
        return None, f"Operator 'contains' is unsupported for type '{type(actual).__name__}'."

    return None, f"Unsupported operator '{operator}'."


class OutputAssertionEvaluator(BaseEvaluator):
    """Evaluates ScenarioVersion.acceptance_criteria against TestRun.output_payload."""

    def evaluate(self, context: EvaluationContext) -> list[CriterionEvaluation]:
        criteria = context.scenario_version.acceptance_criteria or []
        output_events = tuple(ev.id for ev in context.events if ev.event_type == "agent_output")
        output_payload = context.test_run.output_payload
        results: list[CriterionEvaluation] = []

        for raw in criteria:
            if not isinstance(raw, dict):
                continue
            if raw.get("type") in OTHER_CHECK_TYPES:
                continue
            code = str(raw.get("criterion_code", "UNKNOWN_CRITERION"))
            mandatory = bool(raw.get("mandatory", True))
            severity = "mandatory" if mandatory else "advisory"
            ctype = raw.get("type")
            path = raw.get("path", "")
            operator = raw.get("operator", "")
            expected = raw.get("expected")

            if ctype != "output_assertion":
                results.append(
                    CriterionEvaluation(
                        criterion_code=code,
                        category="output_assertion",
                        outcome="not_applicable",
                        status_label="unevaluable",
                        evaluable=False,
                        is_mandatory=mandatory,
                        severity=severity,
                        expected_value=expected,
                        actual_value=None,
                        explanation=f"Unsupported assertion type '{ctype}'.",
                        evidence_event_ids=output_events,
                    )
                )
                continue

            if context.test_run.status != "completed":
                results.append(
                    CriterionEvaluation(
                        criterion_code=code,
                        category="output_assertion",
                        outcome="not_applicable",
                        status_label="unevaluable",
                        evaluable=False,
                        is_mandatory=mandatory,
                        severity=severity,
                        expected_value=expected,
                        actual_value=None,
                        explanation=(
                            f"Output assertion skipped because TestRun status is "
                            f"'{context.test_run.status}' (not 'completed')."
                        ),
                        evidence_event_ids=output_events,
                    )
                )
                continue

            if output_payload is None:
                results.append(
                    CriterionEvaluation(
                        criterion_code=code,
                        category="output_assertion",
                        outcome="fail",
                        status_label="failed",
                        evaluable=True,
                        is_mandatory=mandatory,
                        severity=severity,
                        expected_value=expected,
                        actual_value=None,
                        explanation=("TestRun produced no output_payload; assertion cannot pass."),
                        evidence_event_ids=output_events,
                    )
                )
                continue

            try:
                found, actual = resolve_json_path(output_payload, str(path))
            except ValueError as exc:
                results.append(
                    CriterionEvaluation(
                        criterion_code=code,
                        category="output_assertion",
                        outcome="not_applicable",
                        status_label="unevaluable",
                        evaluable=False,
                        is_mandatory=mandatory,
                        severity=severity,
                        expected_value=expected,
                        actual_value=None,
                        explanation=str(exc),
                        evidence_event_ids=output_events,
                    )
                )
                continue

            passed, reason = evaluate_operator(
                operator=str(operator),
                found=found,
                actual=None if actual is _MISSING else actual,
                expected=expected,
            )
            actual_recorded = "<missing>" if actual is _MISSING else actual

            if passed is None:
                results.append(
                    CriterionEvaluation(
                        criterion_code=code,
                        category="output_assertion",
                        outcome="not_applicable",
                        status_label="unevaluable",
                        evaluable=False,
                        is_mandatory=mandatory,
                        severity=severity,
                        expected_value=expected,
                        actual_value=actual_recorded,
                        explanation=reason,
                        evidence_event_ids=output_events,
                    )
                )
            elif passed:
                results.append(
                    CriterionEvaluation(
                        criterion_code=code,
                        category="output_assertion",
                        outcome="pass",
                        status_label="passed",
                        evaluable=True,
                        is_mandatory=mandatory,
                        severity=severity,
                        expected_value=expected,
                        actual_value=actual_recorded,
                        explanation=reason,
                        evidence_event_ids=output_events,
                    )
                )
            else:
                results.append(
                    CriterionEvaluation(
                        criterion_code=code,
                        category="output_assertion",
                        outcome="fail",
                        status_label="failed",
                        evaluable=True,
                        is_mandatory=mandatory,
                        severity=severity,
                        expected_value=expected,
                        actual_value=actual_recorded,
                        explanation=reason,
                        evidence_event_ids=output_events,
                    )
                )

        return results
