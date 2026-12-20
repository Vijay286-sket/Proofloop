# ProofLoop Deterministic Agent Evaluation Engine (Phase 7)

## Overview

Phase 7 evaluates terminal `TestRun` records (`completed`, `failed`, `timed_out`) deterministically against their exact immutable `ScenarioVersion`, `ExecutionEvent`s, and bound `PolicyVersion`s — persisting `Evaluation`, `EvaluationResult`, and `EvaluationResultEvidence` records without re-executing the agent.

## Evaluators (`backend/app/evaluation/`)

1. **`ExecutionStatusEvaluator`:** Checks `TestRun.status == "completed"` (`EXECUTION_STATUS`) and `output_payload is not None` (`EXECUTION_OUTPUT_PRESENT`), linking to `agent_completed`/`agent_output` or `execution_error` events.
2. **`OutputAssertionEvaluator`:** Evaluates `ScenarioVersion.acceptance_criteria` safely without `eval`/`exec`, distinguishing missing keys (`<missing>`) from `null`, supporting `equals`, `not_equals`, `exists`, `not_exists`, `greater_than`, `greater_than_or_equal`, `less_than`, `less_than_or_equal`, and `contains`, and marking malformed paths/incompatible types as `unevaluable`.
3. **`ToolUsageEvaluator`:** Evaluates `ScenarioVersion.expected_tools` (`required`, `forbidden`, `max_calls`) from `tool_selected`, `tool_result`, and `TOOL_NOT_ALLOWED`/`TOOL_EXECUTION_ERROR` events.
4. **`PolicyEvaluator`:** Evaluates bound `PolicyVersion`s (`mandatory` vs `advisory`) for supported `deterministic` rule kinds (`forbidden_tool`, `max_tool_calls`, `required_output_field`, `output_assertion`). Unsupported `rule_type`s (e.g. `hybrid`) or unknown `rule_kind`s are recorded as `unevaluable` (`not_applicable`), never silently passed.

## Scoring & Statuses

- **Formula:** `score = round((passed_evaluable / total_evaluable) * 100, 2)` (returns `null` when `total_evaluable == 0`).
- **Unevaluable criteria** are excluded from the denominator.
- **Overall status:** `'failed'` if `TestRun.status` is `failed`/`timed_out` or any mandatory criterion failed; `'error'` if `total_evaluable == 0`; `'passed'` otherwise.
- **Note:** A high numeric score never implies production readiness independently of mandatory policy failures.

## API Endpoints (`/api/v1/evaluations`)

- `POST /api/v1/evaluations` (`admin`, `engineer`) — acquires `SELECT ... FOR UPDATE` on `TestRun` to prevent concurrent duplicate evaluations (`409 EVALUATION_ALREADY_EXISTS`), evaluates, and persists results + same-run `EvaluationResultEvidence`.
- `GET /api/v1/evaluations/{evaluation_id}` (all authenticated roles)
- `GET /api/v1/evaluations/{evaluation_id}/results` (all authenticated roles; paginated)
- `GET /api/v1/evaluations/{evaluation_id}/results/{result_id}/evidence` (all authenticated roles; ordered by `sequence_no ASC`)
