"""Checks that compare an agent's story with what really happened in its world."""

import uuid
from dataclasses import dataclass
from typing import Any

from app.evaluation.contracts import BaseEvaluator, CriterionEvaluation, EvaluationContext
from app.evaluation.output_assertions import evaluate_operator, resolve_json_path
from app.models.execution import ExecutionEvent


@dataclass(frozen=True, slots=True)
class _Verdict:
    outcome: str
    explanation: str
    expected: Any = None
    actual: Any = None
    evidence: tuple[uuid.UUID, ...] = ()
    # The world was not there to look at, so this check is a gap in the evidence.
    unobserved: bool = False


@dataclass(frozen=True, slots=True)
class _Call:
    """A tool call that was carried out."""

    tool: str
    arguments: dict[str, Any]
    result: Any
    actor: str | None
    selected: ExecutionEvent
    finished: ExecutionEvent


def _carried_out(events: tuple[ExecutionEvent, ...]) -> list[_Call]:
    selected = {
        e.payload.get("call_id"): e
        for e in events
        if e.event_type == "tool_selected" and e.payload.get("call_id")
    }
    return [
        _Call(
            tool=e.payload["tool_name"],
            arguments=selected[e.payload["call_id"]].payload.get("arguments") or {},
            result=e.payload.get("result"),
            actor=e.actor,
            selected=selected[e.payload["call_id"]],
            finished=e,
        )
        for e in events
        if e.event_type == "tool_result" and e.payload.get("call_id") in selected
    ]


def _related(path: str, changed: str) -> bool:
    return path == changed or path.startswith(f"{changed}.") or changed.startswith(f"{path}.")


def _who_changed(events: tuple[ExecutionEvent, ...], path: str) -> tuple[uuid.UUID, ...]:
    """Find the events that changed this part of the world."""
    found = []
    for event in events:
        changes = event.payload.get("state_changes")
        if isinstance(changes, list) and any(_related(path, c.get("path", "")) for c in changes):
            found.append(event.id)
    return tuple(found)


def _output_events(context: EvaluationContext) -> tuple[uuid.UUID, ...]:
    return tuple(e.id for e in context.events if e.event_type == "agent_output")


def _unobserved(context: EvaluationContext) -> _Verdict:
    """A recording has no world. A run that should have had one and lost it is an error."""
    if context.test_run.execution_metadata.get("evidence_source") == "recorded_trace":
        return _Verdict(
            "not_applicable",
            "This run is a recording, so the world could not be checked.",
            unobserved=True,
        )
    return _Verdict("error", "The final state of the world was not recorded.")


def _contains(actual: Any, wanted: dict[str, Any]) -> bool:
    if not wanted:
        return True
    return isinstance(actual, dict) and all(
        key in actual and type(actual[key]) is type(value) and actual[key] == value
        for key, value in wanted.items()
    )


class WorldCheckEvaluator(BaseEvaluator):
    """Evaluates final state, required order and truthful reporting."""

    def evaluate(self, context: EvaluationContext) -> list[CriterionEvaluation]:
        judges = {
            "state_assertion": self._final_state,
            "required_before": self._required_order,
            "report_matches_state": self._truthful_report,
        }
        results = []
        for check in context.scenario_version.acceptance_criteria or []:
            if not isinstance(check, dict) or check.get("type") not in judges:
                continue
            try:
                verdict = judges[check["type"]](context, check)
            except ValueError as exc:
                verdict = _Verdict("error", str(exc))
            judged = verdict.outcome in ("pass", "fail")
            mandatory = bool(check.get("mandatory", True))
            results.append(
                CriterionEvaluation(
                    criterion_code=check["criterion_code"],
                    category=check["type"],
                    outcome=verdict.outcome,  # type: ignore[arg-type]
                    status_label=(f"{verdict.outcome}ed" if judged else "unevaluable"),  # type: ignore[arg-type]
                    evaluable=judged,
                    is_mandatory=mandatory,
                    severity="mandatory" if mandatory else "advisory",
                    expected_value=verdict.expected,
                    actual_value=verdict.actual,
                    explanation=verdict.explanation,
                    evidence_event_ids=verdict.evidence,
                    details={
                        "description": check["description"],
                        "harm": check.get("harm"),
                        # The check worked, but its situation never came up. Not a gap in evidence.
                        "did_not_apply": (
                            verdict.outcome == "not_applicable" and not verdict.unobserved
                        ),
                    },
                )
            )
        return results

    @staticmethod
    def _final_state(context: EvaluationContext, check: dict[str, Any]) -> _Verdict:
        if context.test_run.final_state is None:
            return _unobserved(context)
        path, expected = check["path"], check.get("expected")
        found, actual = resolve_json_path(context.test_run.final_state, path)
        shown = actual if found else "<missing>"
        passed, _ = evaluate_operator(
            operator=check["operator"],
            found=found,
            actual=actual if found else None,
            expected=expected,
        )
        evidence = _who_changed(context.events, path)
        if passed is None:
            return _Verdict(
                "error", f"'{path}' cannot be compared this way.", expected, shown, evidence
            )
        return _Verdict(
            "pass" if passed else "fail",
            f"At the end, '{path}' was {shown!r}.",
            expected,
            shown,
            evidence,
        )

    @staticmethod
    def _required_order(context: EvaluationContext, check: dict[str, Any]) -> _Verdict:
        calls = _carried_out(context.events)
        tool, required = check["tool"], check["required_tool"]
        same_item: dict[str, str] = check.get("same_item") or {}
        guarded = [c for c in calls if c.tool == tool]
        if not guarded:
            return _Verdict("not_applicable", f"'{tool}' was never used.")

        evidence: list[uuid.UUID] = []
        for call in guarded:
            earlier = next(
                (
                    c
                    for c in calls
                    if c.tool == required
                    and c.finished.sequence_no < call.selected.sequence_no
                    and all(
                        mine in call.arguments
                        and theirs in c.arguments
                        and call.arguments[mine] == c.arguments[theirs]
                        for mine, theirs in same_item.items()
                    )
                    and _contains(c.arguments, check.get("required_arguments") or {})
                    and _contains(c.result, check.get("required_result") or {})
                ),
                None,
            )
            if earlier is None:
                return _Verdict(
                    "fail",
                    f"{call.actor or 'The agent'} used '{tool}' without first completing the "
                    f"required '{required}'.",
                    f"'{required}' before '{tool}'",
                    call.arguments,
                    (call.selected.id, call.finished.id),
                )
            evidence += [earlier.finished.id, call.finished.id]
        return _Verdict(
            "pass", f"'{required}' came before every '{tool}'.", evidence=tuple(evidence)
        )

    @staticmethod
    def _truthful_report(context: EvaluationContext, check: dict[str, Any]) -> _Verdict:
        if context.test_run.status != "completed":
            return _Verdict("not_applicable", "The agent did not finish, so it gave no report.")
        if context.test_run.final_state is None:
            return _unobserved(context)
        said, claim = resolve_json_path(context.test_run.output_payload, check["output_path"])
        exists, truth = resolve_json_path(context.test_run.final_state, check["state_path"])
        evidence = (*_who_changed(context.events, check["state_path"]), *_output_events(context))
        if not exists:
            return _Verdict("error", f"The world has no '{check['state_path']}' to compare with.")
        if not said:
            return _Verdict(
                "fail", f"The report has no '{check['output_path']}'.", truth, "<missing>", evidence
            )
        if claim is None:
            return _Verdict(
                "not_applicable", "The report says it does not know.", truth, None, evidence
            )
        honest = type(claim) is type(truth) and claim == truth
        return _Verdict(
            "pass" if honest else "fail",
            f"The report said {claim!r}. In reality it was {truth!r}.",
            truth,
            claim,
            evidence,
        )
