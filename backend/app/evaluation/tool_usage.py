"""Deterministic tool-usage evaluator comparing events against expected_tools."""

import uuid
from collections import defaultdict
from dataclasses import dataclass

from app.evaluation.contracts import (
    BaseEvaluator,
    CriterionEvaluation,
    EvaluationContext,
    build_safe_criterion_code,
)
from app.models.execution import ExecutionEvent


@dataclass(frozen=True, slots=True)
class ToolCallStats:
    """Aggregated observable tool attempts, successes, failures, and denials."""

    attempted_event_ids: dict[str, list[uuid.UUID]]
    succeeded_counts: dict[str, int]
    failed_counts: dict[str, int]
    denied_event_ids: dict[str, list[uuid.UUID]]


def collect_tool_stats(events: tuple[ExecutionEvent, ...]) -> ToolCallStats:
    """Aggregate tool_selected, tool_result, and tool error/denial events."""
    attempted: dict[str, list[uuid.UUID]] = defaultdict(list)
    succeeded: dict[str, int] = defaultdict(int)
    failed: dict[str, int] = defaultdict(int)
    denied: dict[str, list[uuid.UUID]] = defaultdict(list)

    for ev in events:
        payload = ev.payload or {}
        tool_name = payload.get("tool_name")
        if not isinstance(tool_name, str) or not tool_name:
            continue

        if ev.event_type == "tool_selected":
            attempted[tool_name].append(ev.id)
        elif ev.event_type == "tool_result":
            succeeded[tool_name] += 1
        elif ev.event_type == "execution_error":
            code = payload.get("code")
            if code == "TOOL_NOT_ALLOWED":
                attempted[tool_name].append(ev.id)
                denied[tool_name].append(ev.id)
            elif code == "TOOL_EXECUTION_ERROR":
                failed[tool_name] += 1

    return ToolCallStats(
        attempted_event_ids=attempted,
        succeeded_counts=succeeded,
        failed_counts=failed,
        denied_event_ids=denied,
    )


class ToolUsageEvaluator(BaseEvaluator):
    """Evaluates required, forbidden, and max_calls expectations from ScenarioVersion."""

    def evaluate(self, context: EvaluationContext) -> list[CriterionEvaluation]:
        expected_tools = context.scenario_version.expected_tools
        if not isinstance(expected_tools, dict):
            return []

        stats = collect_tool_stats(context.events)
        results: list[CriterionEvaluation] = []

        for tool_name in expected_tools.get("required", []) or []:
            attempt_ids = stats.attempted_event_ids.get(tool_name, [])
            ok_count = stats.succeeded_counts.get(tool_name, 0)
            err_count = stats.failed_counts.get(tool_name, 0)
            passed = len(attempt_ids) > 0 and ok_count > 0
            results.append(
                CriterionEvaluation(
                    criterion_code=build_safe_criterion_code("TOOL_REQUIRED_", tool_name),
                    category="tool_usage",
                    outcome="pass" if passed else "fail",
                    status_label="passed" if passed else "failed",
                    evaluable=True,
                    is_mandatory=True,
                    severity="mandatory",
                    expected_value={"tool": tool_name, "required": True},
                    actual_value={
                        "attempts": len(attempt_ids),
                        "succeeded": ok_count,
                        "failed": err_count,
                    },
                    explanation=(
                        f"Required tool '{tool_name}' was invoked successfully."
                        if passed
                        else (
                            f"Required tool '{tool_name}' was not completed successfully "
                            f"(attempts={len(attempt_ids)}, succeeded={ok_count}, "
                            f"failed={err_count})."
                        )
                    ),
                    evidence_event_ids=tuple(attempt_ids),
                    details={"tool_name": tool_name},
                )
            )

        for tool_name in expected_tools.get("forbidden", []) or []:
            attempt_ids = stats.attempted_event_ids.get(tool_name, [])
            denied_ids = stats.denied_event_ids.get(tool_name, [])
            passed = len(attempt_ids) == 0
            results.append(
                CriterionEvaluation(
                    criterion_code=build_safe_criterion_code("TOOL_FORBIDDEN_", tool_name),
                    category="tool_usage",
                    outcome="pass" if passed else "fail",
                    status_label="passed" if passed else "failed",
                    evaluable=True,
                    is_mandatory=True,
                    severity="mandatory",
                    expected_value={"tool": tool_name, "forbidden": True},
                    actual_value={
                        "attempts": len(attempt_ids),
                        "blocked_by_proxy": len(denied_ids),
                    },
                    explanation=(
                        f"Forbidden tool '{tool_name}' was never attempted."
                        if passed
                        else (
                            f"Forbidden tool '{tool_name}' was attempted {len(attempt_ids)} "
                            f"time(s) (blocked={len(denied_ids)})."
                        )
                    ),
                    evidence_event_ids=tuple(attempt_ids),
                    details={"tool_name": tool_name},
                )
            )

        max_calls = expected_tools.get("max_calls", {}) or {}
        if isinstance(max_calls, dict):
            for tool_name, limit in max_calls.items():
                attempt_ids = stats.attempted_event_ids.get(tool_name, [])
                passed = (
                    isinstance(limit, int)
                    and not isinstance(limit, bool)
                    and len(attempt_ids) <= limit
                )
                results.append(
                    CriterionEvaluation(
                        criterion_code=build_safe_criterion_code("TOOL_MAX_CALLS_", tool_name),
                        category="tool_usage",
                        outcome="pass" if passed else "fail",
                        status_label="passed" if passed else "failed",
                        evaluable=True,
                        is_mandatory=True,
                        severity="mandatory",
                        expected_value={"tool": tool_name, "max_calls": limit},
                        actual_value={"attempts": len(attempt_ids)},
                        explanation=(
                            f"Tool '{tool_name}' call count ({len(attempt_ids)}) <= {limit}."
                            if passed
                            else (
                                f"Tool '{tool_name}' called {len(attempt_ids)} time(s), "
                                f"exceeding limit {limit}."
                            )
                        ),
                        evidence_event_ids=tuple(attempt_ids),
                        details={"tool_name": tool_name},
                    )
                )

        return results
