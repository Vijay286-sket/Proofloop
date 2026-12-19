# ProofLoop Agent Registry & Adapter Contract (Phase 4)

## Overview

Phase 4 provides:
1. **Agent Registry API** (`/api/v1/agents`) backed by Phase 2 `Agent` and immutable `AgentVersion` models.
2. **Framework-Independent Adapter Contract** (`app/agents/`) supporting **Custom Python** and **LangGraph** (`langgraph`) in MVP, with **LangChain** deferred to a future release.

## Agent Registry Endpoints

- `POST /api/v1/agents` (`admin`, `engineer`) — register logical agent (`409 DUPLICATE_AGENT_SLUG` on conflict).
- `GET /api/v1/agents` (all 4 roles) — list agents (`?is_active=` filter).
- `GET /api/v1/agents/{agent_id}` (all 4 roles) — get agent details.
- `PATCH /api/v1/agents/{agent_id}` (`admin`, `engineer`) — update mutable metadata (`slug` immutable).
- `POST /api/v1/agents/{agent_id}/versions` (`admin`, `engineer`) — register immutable version (`custom_python` or `langgraph`), validate entrypoint prefix, redact secrets in `config_snapshot`, preserve absent optional provenance as `NULL`.
- `GET /api/v1/agents/{agent_id}/versions` (all 4 roles) — list versions for an agent.
- `GET /api/v1/agents/{agent_id}/versions/{version_id}` (all 4 roles) — get version scoped strictly to `agent_id` (`404` on cross-agent lookup).

## Adapter Contract & Safety Boundaries

- **Normalized Contract (`app/agents/contracts.py`):** `AgentExecutionInput`, `AgentExecutionContext`, `AgentExecutionResult`, `AdapterEvent`, `AdapterError`, `ExecutionMetadata`.
- **Thread-Safe `EventCollector`:** Monotonic `sequence_no`, UTC timestamps, finalize-once semantics; events arriving after finalization are dropped and counted in `metadata.late_events_dropped`.
- **Soft-Timeout Semantics:** Execution runs in a `ThreadPoolExecutor` without waiting on shutdown when timed out (`status="timed_out"`, `may_still_be_running=True`). Python threads cannot forcibly kill CPU-bound loops; process/container isolation is future hardening for untrusted workloads.
- **Trusted-Code Limitation:** Entrypoint prefix allowlists and `ToolProxy` (`allowed_tools`) protect against accidental misuse on trusted local code; they are **not** a security sandbox against malicious Python.
- **Redaction & Payload Limits:** Nested secret-like keys (`password`, `api_key`, `token`, `authorization`, etc.) and `Bearer` strings are redacted, and oversized payloads are bounded.
- **No Hidden Chain-of-Thought:** Only explicitly observed inputs, outputs, graph node updates, tool calls, tool results, and errors are recorded.
