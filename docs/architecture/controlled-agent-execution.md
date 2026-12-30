# ProofLoop Controlled Agent Execution (Phase 6)

## Overview

Phase 6 orchestrates controlled execution of registered `AgentVersion`s against immutable `ScenarioVersion`s under `/api/v1/runs`, persisting `TestRun` records and ordered `ExecutionEvent` traces using Phase 2 models and Phase 4 adapters. No database schema migration is required.

## Execution Lifecycle & Transaction Strategy

`TestRun.status` transitions strictly: `pending` → `running` → terminal (`completed` | `failed` | `timed_out`).

1. **Validate & Create (`pending`):** Verify `AgentVersion`, `ScenarioVersion`, active parent `Agent`/`Scenario`, the scenario's environment, and adapter availability; insert `TestRun(status="pending")` and commit.
2. **Start (`running`):** Set `status="running"` and `started_at` and commit.
3. **Execute Outside DB Transaction:** Start a fresh world from the scenario's `EnvironmentVersion` and `ScenarioVersion.mock_state_seed`, derive `allowed_tools` by removing `ScenarioVersion.expected_tools.forbidden`, and invoke `adapter.execute(agent_input, context)`.
4. **Finalize & Persist Evidence:** Acquire `SELECT ... FOR UPDATE` on `TestRun` (preventing duplicate finalization), persist `ExecutionEvent`s in sequence order, and commit terminal `status`, `output_payload`, `error_summary`, `execution_metadata`, and `completed_at`. If event persistence fails, a recovery update marks the run `failed` (`EVENT_PERSISTENCE_ERROR`) so runs never remain stuck in `running`.

## Environments & Security Boundaries

- **Every scenario version names an environment.** There are no built-in tools. Versions made before this rule have none, and running them returns `409 SCENARIO_HAS_NO_ENVIRONMENT`. Create a new version with an environment instead.
- **Each run gets its own world**, so runs cannot affect each other. If the environment's code changed after registration, the run is refused (`409 ENVIRONMENT_CHANGED`).
- **Blocked calls:** A `TOOL_NOT_ALLOWED` event records the tool name and the redacted arguments the agent tried to use. Arguments are size-limited separately, so an oversized call cannot hide the attempt.
- **Limitation:** In-process `ToolProxy` allowlists and `ThreadPoolExecutor` soft-timeouts (`may_still_be_running=True`) apply to **trusted local Python code only** and are not an OS/container sandbox.

## Repeated Trials

`POST /api/v1/trial-batches` (`admin`, `engineer`) queues 1 to 100 trials and returns 202. `python -m app.cli.worker` runs them.

- **Statuses:** `queued` → `running` → `completed` or `stopped` (with a `stop_reason`).
- **Stopping:** `POST /api/v1/trial-batches/{batch_id}/stop` ends a queued batch at once, and a running one after its current trial. Finished trials are still judged.
- **Restart:** if the worker dies, the next one continues the batch. The interrupted trial is marked invalid.
- **`worker_online`** in the list response tells whether any worker is on.

See [ADR-0002](../decisions/ADR-0002-queued-trials.md) for the reasons.

## API Endpoints

- `POST /api/v1/runs` (`admin`, `engineer`) — execute `agent_version_id` against `scenario_version_id` synchronously.
- `GET /api/v1/runs` (all authenticated roles) — paginated list with `agent_version_id`, `scenario_version_id`, `status` filters.
- `GET /api/v1/runs/{run_id}` (all authenticated roles) — retrieve `TestRun`.
- `GET /api/v1/runs/{run_id}/events` (all authenticated roles) — paginated `ExecutionEvent`s ordered by `sequence_no ASC`.
