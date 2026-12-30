# ADR-0002: Queued Trials and the Worker Process

- **Decision ID:** ADR-0002
- **Title:** Run trials in a separate worker, with PostgreSQL as the queue
- **Status:** Accepted
- **Date:** 2026-12-22

## Context

One batch of trials can take many minutes, which is too long for a web request. Until now, trials could only be started from the command line. The product owner approved a background worker and a "Run trials" button.

## Options Considered

1. **FastAPI `BackgroundTasks`:** nothing to add, but queued work is lost when the API restarts, and agents would run inside the API process.
2. **Redis with Celery:** mature, but adds a service and a dependency that `AGENTS.md` §6.2 defers.
3. **PostgreSQL as the queue, with our own small worker:** no new service or package.

## Decision

Option 3.

- `POST /api/v1/trial-batches` stores a `trial_batches` row with status `queued` and returns 202.
- `python -m app.cli.worker` runs the oldest unfinished batch, one batch at a time.
- A runner holds a PostgreSQL **advisory lock** on its batch. PostgreSQL releases it when the runner's connection ends, so no heartbeat or timeout is needed. The command-line tool takes the same lock.
- Each batch runs in its own process.
- What is left to do is worked out from the stored trials. A resumed batch continues with the next trial number, and never repeats a finished trial.

## Reasoning

- The request and its results are in the same database, so neither can exist without the other.
- A separate process per batch loads the agent's current code, and contains crashes and agents that never return.

## Trade-offs

- The worker polls every 2 seconds.
- A trial that was interrupted is recorded as **invalid**, not repeated. It never counts as a pass, so by default that batch ends with `insufficient_evidence` unless another trial failed.
- If a batch's own process crashes, the batch is stopped with a reason. It is not retried, because the same agent would probably crash it again.
- If the lock's connection drops while the worker itself lives, a second worker could take over the batch. The unique `(batch_id, trial_number)` constraint prevents duplicate trials, but one trial may be marked invalid.

## Consequences

- A worker must run next to the API. The Test Results page says so when none is on.
- Several workers can run at once, each on a different batch.
- The process is **not** a security sandbox. Only trusted agent code may run (`AGENTS.md`, Phase 6).
- `POST /api/v1/runs` still runs a single test inside the web request.

## Revisit Conditions

- Many batches wait at the same time, or customers need fair sharing between them.
- Untrusted agents must run, which needs real isolation.
