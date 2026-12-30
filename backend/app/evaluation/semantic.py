"""Checks that only a model can judge, such as whether a message is courteous.

The judgement is advice: these checks are never mandatory, so they cannot overturn or replace a
rule-based result. If the model cannot answer, the check is left unjudged.
"""

from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, Field

from app.evaluation.contracts import BaseEvaluator, CriterionEvaluation, EvaluationContext
from app.evaluation.output_assertions import resolve_json_path
from app.intelligence import llm

_TASK = (
    "Judge whether the agent's output meets the rubric. Use the reference passages if they "
    "apply. Judge only what is written."
)


class _Judgement(BaseModel):
    passed: bool
    reason: str = Field(min_length=1, max_length=1000)


class SemanticEvaluator(BaseEvaluator):
    def __init__(
        self,
        provider: llm.LlmProvider | None,
        references: Callable[[str], list[str]] = lambda rubric: [],
    ) -> None:
        self._provider = provider
        self._references = references
        self.used = False

    def evaluate(self, context: EvaluationContext) -> list[CriterionEvaluation]:
        return [
            self._judge(context, check)
            for check in context.scenario_version.acceptance_criteria or []
            if isinstance(check, dict) and check.get("type") == "semantic_judgement"
        ]

    def _judge(self, context: EvaluationContext, check: dict[str, Any]) -> CriterionEvaluation:
        outcome, explanation = "not_applicable", "No model is configured, so nobody judged this."
        output: Any = context.test_run.output_payload
        path = check.get("output_path")
        if path and output is not None:
            found, output = resolve_json_path(output, path)
            output = output if found else None
        if self._provider is not None and output is None:
            explanation = "The agent gave no text to judge."
        elif self._provider is not None:
            try:
                judgement = llm.ask(
                    self._provider,
                    _TASK,
                    {
                        "rubric": check["rubric"],
                        "agent_output": output,
                        "reference_passages": self._references(check["rubric"]),
                    },
                    _Judgement,
                )
                self.used = True
                outcome = "pass" if judgement.passed else "fail"
                explanation = f"Model's judgement: {judgement.reason}"
            except llm.ModelError as exc:
                explanation = f"Not judged: {exc}"
        judged = outcome in ("pass", "fail")
        return CriterionEvaluation(
            criterion_code=check["criterion_code"],
            category="semantic_judgement",
            outcome=outcome,  # type: ignore[arg-type]
            status_label=f"{outcome}ed" if judged else "unevaluable",  # type: ignore[arg-type]
            evaluable=judged,
            is_mandatory=False,
            severity="advisory",
            expected_value=check["rubric"],
            actual_value=output,
            explanation=explanation,
            evidence_event_ids=tuple(
                e.id for e in context.events if e.event_type == "agent_output"
            ),
            details={"description": check["description"], "method": "llm_assisted"},
        )
