# Agents that run elsewhere, and model-assisted features

Decisions and their reasons: [ADR-0003](../decisions/ADR-0003-external-agents-and-intelligence.md).

Every connection method produces the same records (test run, events, final state), so
evaluation, impact, trials and release assessment work the same for all of them.

## Web address (`http`)

ProofLoop sends one POST per turn:

```json
{"protocol": "proofloop/1", "run_id": "…", "turn": 1,
 "input": {}, "business_context": {}, "config": {},
 "tools": [{"name": "…", "description": "…", "input_schema": {}}],
 "history": [{"tool": "…", "arguments": {}, "ok": true, "result": "…"}]}
```

A failed call has `error` in place of `result`. Reply with either
`{"tool_calls": [{"tool": "…", "arguments": {}}]}` or `{"output": {}}`, and optionally `actor`.

Each request carries `X-ProofLoop-Timestamp` and `X-ProofLoop-Signature`
(`sha256=` + HMAC-SHA256 of `timestamp + "." + body`). The agent version's page shows the key.
`proofloop_sdk.verify_signature` checks it.

## SDK (`sdk`)

```bash
pip install ./sdk
PROOFLOOP_API_KEY=… python -m proofloop_sdk my_agents.on_call:run \
  --url http://localhost:8000 --version <agent version id>
```

```python
def run(task, tools, config):
    tools["inspect"](item="b1")
    return {"report": {}}
```

The background worker leaves these runs alone; they wait for your machine. Open runs live in
the API process's memory, so run one API process.

### LangGraph and CrewAI

Call your graph or crew inside `run`. For CrewAI,
`proofloop_sdk.crewai.crew_tools(tools)` turns the practice tools into CrewAI tools.

Give the agent no other tool. A tool that ProofLoop did not hand out acts for real and is not
recorded.

## Recordings (`trace`)

Upload on the agent's page, or send with an API key to `POST /api/v1/ingest/traces`:

```json
{"agent_version_id": "…", "scenario_version_id": "…", "format": "proofloop",
 "content": "{\"steps\": [{\"type\": \"tool_call\", \"tool\": \"…\", \"arguments\": {}, \"result\": {}}], \"output\": {}}"}
```

Formats: `proofloop`, `jsonl`, `otlp` (OTLP JSON) and `openinference`.

An OpenTelemetry exporter can send directly:

```bash
OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=http://localhost:8000/api/v1/ingest/otlp/v1/traces
OTEL_EXPORTER_OTLP_TRACES_HEADERS="Authorization=Bearer%20<key>,X-ProofLoop-Agent-Version=<id>,X-ProofLoop-Scenario-Version=<id>"
```

A recording has no final world state, so state checks are reported as not judged, and a
release report never says plainly "ready" on recordings.

## Model-assisted features

Off until `LLM_BASE_URL`, `LLM_API_KEY` and `LLM_MODEL` are set. The service receives text from
tests, runs and documents.

| Feature | Limit |
|---|---|
| Judge wording (`semantic_judgement` rule) | Warning only |
| Explain a failure | Claims that cite no recorded step are dropped |
| Suggest tests | Drafts; a person saves them |
| Summarize a report | The report itself is written without a model |
| Release decision | A person records it; the recommendation never changes |

Documents are searched by PostgreSQL full-text search, plus vector similarity when
`EMBEDDING_MODEL` is set. pgvector is not used.
