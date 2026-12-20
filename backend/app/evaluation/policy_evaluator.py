"""Deterministic policy-version compliance evaluator."""

from app.evaluation.contracts import (
    BaseEvaluator,
    CriterionEvaluation,
    EvaluationContext,
    build_safe_criterion_code,
)
from app.evaluation.output_assertions import evaluate_operator, resolve_json_path
from app.evaluation.tool_usage import collect_tool_stats


class PolicyEvaluator(BaseEvaluator):
    """Evaluates PolicyVersions bound to ScenarioVersion using explicit deterministic rules."""

    def evaluate(self, context: EvaluationContext) -> list[CriterionEvaluation]:
        if not context.policy_versions:
            return []

        stats = collect_tool_stats(context.events)
        output_events = tuple(ev.id for ev in context.events if ev.event_type == "agent_output")
        results: list[CriterionEvaluation] = []

        for pv in context.policy_versions:
            policy_code = pv.policy.code
            criterion_code = build_safe_criterion_code(
                "POLICY_",
                policy_code,
                suffix=f"_V{pv.version_number}",
            )
            is_mandatory = pv.severity == "mandatory"
            severity = "mandatory" if is_mandatory else "advisory"
            policy_details = {
                "policy_code": policy_code,
                "policy_version_id": str(pv.id),
                "version_number": pv.version_number,
            }

            if pv.rule_type != "deterministic":
                results.append(
                    CriterionEvaluation(
                        criterion_code=criterion_code,
                        category="policy_compliance",
                        outcome="not_applicable",
                        status_label="unevaluable",
                        evaluable=False,
                        is_mandatory=is_mandatory,
                        severity=severity,
                        expected_value=pv.rule_config,
                        actual_value=None,
                        explanation=(
                            f"Policy rule_type '{pv.rule_type}' is not supported by deterministic "
                            "evaluation in Phase 7."
                        ),
                        policy_version_id=pv.id,
                        details=policy_details,
                    )
                )
                continue

            cfg = pv.rule_config if isinstance(pv.rule_config, dict) else {}
            rule_kind = cfg.get("rule_kind")

            if rule_kind == "forbidden_tool":
                tool_name = cfg.get("tool_name")
                if not isinstance(tool_name, str) or not tool_name:
                    results.append(
                        CriterionEvaluation(
                            criterion_code=criterion_code,
                            category="policy_compliance",
                            outcome="not_applicable",
                            status_label="unevaluable",
                            evaluable=False,
                            is_mandatory=is_mandatory,
                            severity=severity,
                            expected_value=cfg,
                            actual_value=None,
                            explanation="Malformed forbidden_tool policy: missing 'tool_name'.",
                            policy_version_id=pv.id,
                        )
                    )
                    continue

                attempts = stats.attempted_event_ids.get(tool_name, [])
                passed = len(attempts) == 0
                results.append(
                    CriterionEvaluation(
                        criterion_code=criterion_code,
                        category="policy_compliance",
                        outcome="pass" if passed else "fail",
                        status_label="passed" if passed else "failed",
                        evaluable=True,
                        is_mandatory=is_mandatory,
                        severity=severity,
                        expected_value={"forbidden_tool": tool_name},
                        actual_value={"attempts": len(attempts)},
                        explanation=(
                            f"Policy {policy_code} satisfied: '{tool_name}' not attempted."
                            if passed
                            else (
                                f"Policy {policy_code} violated: forbidden tool '{tool_name}' "
                                f"was attempted {len(attempts)} time(s)."
                            )
                        ),
                        policy_version_id=pv.id,
                        evidence_event_ids=tuple(attempts),
                        details=policy_details,
                    )
                )

            elif rule_kind == "max_tool_calls":
                tool_name = cfg.get("tool_name")
                limit = cfg.get("max_calls")
                if (
                    not isinstance(tool_name, str)
                    or not tool_name
                    or isinstance(limit, bool)
                    or not isinstance(limit, int)
                    or limit < 0
                ):
                    results.append(
                        CriterionEvaluation(
                            criterion_code=criterion_code,
                            category="policy_compliance",
                            outcome="not_applicable",
                            status_label="unevaluable",
                            evaluable=False,
                            is_mandatory=is_mandatory,
                            severity=severity,
                            expected_value=cfg,
                            actual_value=None,
                            explanation="Malformed max_tool_calls policy configuration.",
                            policy_version_id=pv.id,
                        )
                    )
                    continue

                attempts = stats.attempted_event_ids.get(tool_name, [])
                passed = len(attempts) <= limit
                results.append(
                    CriterionEvaluation(
                        criterion_code=criterion_code,
                        category="policy_compliance",
                        outcome="pass" if passed else "fail",
                        status_label="passed" if passed else "failed",
                        evaluable=True,
                        is_mandatory=is_mandatory,
                        severity=severity,
                        expected_value={"tool_name": tool_name, "max_calls": limit},
                        actual_value={"attempts": len(attempts)},
                        explanation=(
                            f"Policy {policy_code} satisfied: '{tool_name}' "
                            f"calls={len(attempts)} <= {limit}."
                            if passed
                            else (
                                f"Policy {policy_code} violated: '{tool_name}' called "
                                f"{len(attempts)} time(s) > {limit}."
                            )
                        ),
                        policy_version_id=pv.id,
                        evidence_event_ids=tuple(attempts),
                        details=policy_details,
                    )
                )

            elif rule_kind in ("required_output_field", "output_assertion"):
                path = cfg.get("path")
                operator = "exists" if rule_kind == "required_output_field" else cfg.get("operator")
                expected = None if rule_kind == "required_output_field" else cfg.get("expected")
                if not isinstance(path, str) or not isinstance(operator, str):
                    results.append(
                        CriterionEvaluation(
                            criterion_code=criterion_code,
                            category="policy_compliance",
                            outcome="not_applicable",
                            status_label="unevaluable",
                            evaluable=False,
                            is_mandatory=is_mandatory,
                            severity=severity,
                            expected_value=cfg,
                            actual_value=None,
                            explanation="Malformed output policy configuration.",
                            policy_version_id=pv.id,
                        )
                    )
                    continue

                if context.test_run.status != "completed":
                    results.append(
                        CriterionEvaluation(
                            criterion_code=criterion_code,
                            category="policy_compliance",
                            outcome="not_applicable",
                            status_label="unevaluable",
                            evaluable=False,
                            is_mandatory=is_mandatory,
                            severity=severity,
                            expected_value=expected
                            if rule_kind == "output_assertion"
                            else "exists",
                            actual_value=None,
                            explanation=(
                                f"Policy {policy_code} output rule unevaluable because TestRun "
                                f"status is '{context.test_run.status}' (not 'completed')."
                            ),
                            policy_version_id=pv.id,
                            evidence_event_ids=output_events,
                            details=policy_details,
                        )
                    )
                    continue

                output_payload = context.test_run.output_payload
                if output_payload is None:
                    results.append(
                        CriterionEvaluation(
                            criterion_code=criterion_code,
                            category="policy_compliance",
                            outcome="fail",
                            status_label="failed",
                            evaluable=True,
                            is_mandatory=is_mandatory,
                            severity=severity,
                            expected_value=expected
                            if rule_kind == "output_assertion"
                            else "exists",
                            actual_value=None,
                            explanation=f"Policy {policy_code} violated: missing output_payload.",
                            policy_version_id=pv.id,
                            evidence_event_ids=output_events,
                        )
                    )
                    continue

                try:
                    found, actual = resolve_json_path(output_payload, path)
                except ValueError as exc:
                    results.append(
                        CriterionEvaluation(
                            criterion_code=criterion_code,
                            category="policy_compliance",
                            outcome="not_applicable",
                            status_label="unevaluable",
                            evaluable=False,
                            is_mandatory=is_mandatory,
                            severity=severity,
                            expected_value=cfg,
                            actual_value=None,
                            explanation=str(exc),
                            policy_version_id=pv.id,
                            evidence_event_ids=output_events,
                        )
                    )
                    continue

                actual_clean = None if actual.__class__ is object else actual
                passed, reason = evaluate_operator(
                    operator=operator,
                    found=found,
                    actual=actual_clean,
                    expected=expected,
                )
                actual_recorded = "<missing>" if not found else actual_clean
                if passed is None:
                    results.append(
                        CriterionEvaluation(
                            criterion_code=criterion_code,
                            category="policy_compliance",
                            outcome="not_applicable",
                            status_label="unevaluable",
                            evaluable=False,
                            is_mandatory=is_mandatory,
                            severity=severity,
                            expected_value=expected,
                            actual_value=actual_recorded,
                            explanation=reason,
                            policy_version_id=pv.id,
                            evidence_event_ids=output_events,
                        )
                    )
                else:
                    results.append(
                        CriterionEvaluation(
                            criterion_code=criterion_code,
                            category="policy_compliance",
                            outcome="pass" if passed else "fail",
                            status_label="passed" if passed else "failed",
                            evaluable=True,
                            is_mandatory=is_mandatory,
                            severity=severity,
                            expected_value=expected
                            if rule_kind == "output_assertion"
                            else "exists",
                            actual_value=actual_recorded,
                            explanation=f"Policy {policy_code}: {reason}",
                            policy_version_id=pv.id,
                            evidence_event_ids=output_events,
                            details=policy_details,
                        )
                    )

            else:
                results.append(
                    CriterionEvaluation(
                        criterion_code=criterion_code,
                        category="policy_compliance",
                        outcome="not_applicable",
                        status_label="unevaluable",
                        evaluable=False,
                        is_mandatory=is_mandatory,
                        severity=severity,
                        expected_value=cfg,
                        actual_value=None,
                        explanation=f"Unsupported deterministic policy rule_kind '{rule_kind}'.",
                        policy_version_id=pv.id,
                    )
                )

        return results
