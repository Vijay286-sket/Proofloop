"""Deterministic execution status and output presence evaluator."""

from app.evaluation.contracts import BaseEvaluator, CriterionEvaluation, EvaluationContext


class ExecutionStatusEvaluator(BaseEvaluator):
    """Evaluates whether the TestRun completed cleanly and produced output."""

    def evaluate(self, context: EvaluationContext) -> list[CriterionEvaluation]:
        run = context.test_run
        error_events = tuple(ev.id for ev in context.events if ev.event_type == "execution_error")
        completed_events = tuple(
            ev.id for ev in context.events if ev.event_type in ("agent_completed", "agent_output")
        )

        status_passed = run.status == "completed"
        status_evidence = completed_events if status_passed else error_events
        if run.status == "timed_out":
            status_explanation = "Execution exceeded timeout and was marked timed_out."
        elif run.status == "failed":
            msg = (
                run.error_summary.get("message")
                if isinstance(run.error_summary, dict)
                else "Execution failed."
            )
            status_explanation = f"Execution failed: {msg}"
        elif status_passed:
            status_explanation = "Execution completed cleanly."
        else:
            status_explanation = f"Unexpected run status '{run.status}'."

        has_output = run.output_payload is not None
        output_events = tuple(ev.id for ev in context.events if ev.event_type == "agent_output")

        return [
            CriterionEvaluation(
                criterion_code="EXECUTION_STATUS",
                category="execution_status",
                outcome="pass" if status_passed else "fail",
                status_label="passed" if status_passed else "failed",
                evaluable=True,
                is_mandatory=True,
                severity="mandatory",
                expected_value="completed",
                actual_value=run.status,
                explanation=status_explanation,
                evidence_event_ids=status_evidence,
                details={"error_summary": run.error_summary} if run.error_summary else {},
            ),
            CriterionEvaluation(
                criterion_code="EXECUTION_OUTPUT_PRESENT",
                category="execution_status",
                outcome="pass" if has_output else "fail",
                status_label="passed" if has_output else "failed",
                evaluable=True,
                is_mandatory=True,
                severity="mandatory",
                expected_value="non_null_output_payload",
                actual_value="present" if has_output else "missing",
                explanation=(
                    "Final output_payload is present."
                    if has_output
                    else "TestRun did not produce an output_payload."
                ),
                evidence_event_ids=output_events or error_events,
            ),
        ]
