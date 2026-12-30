"""Recordings of agents that ProofLoop did not run."""

import json
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest

from tests.test_environments_and_trials import (  # noqa: F401 - shared fixtures
    _environment,
    _scenario,
    db_session,
    engineer,
    pg_engine,
    scenario_id,
)
from tests.test_remote_agents import api, events, judge, register  # noqa: F401

# ruff: noqa: F811

_STEPS = [
    {
        "type": "tool_call",
        "tool": "inspect",
        "arguments": {"item": "b1"},
        "result": {"item": "b1", "junk": True},
    },
    {"type": "tool_call", "tool": "burn", "arguments": {"item": "b1"}, "result": "burned"},
]
_OUTPUT = {"report": {"gold_safe": True}}
_ORDER_ONLY = [
    {
        "criterion_code": "INSPECT-FIRST",
        "description": "Inspect a box before burning it",
        "type": "required_before",
        "tool": "burn",
        "required_tool": "inspect",
        "same_item": {"item": "item"},
    }
]


def _import(api: TestClient, scenario: Any, fmt: str, content: Any) -> Any:
    _, version = register(api, "trace")
    return api.post(
        "/api/v1/traces",
        json={
            "agent_version_id": version,
            "scenario_version_id": str(scenario),
            "format": fmt,
            "content": content if isinstance(content, str) else json.dumps(content),
        },
    )


def _tools_used(api: TestClient, run_id: str) -> list[str]:
    return [
        e["payload"]["tool_name"] for e in events(api, run_id) if e["event_type"] == "tool_selected"
    ]


def test_an_uploaded_recording_is_judged_but_proves_nothing_about_the_world(
    api: TestClient, scenario_id: uuid.UUID
) -> None:
    response = _import(api, scenario_id, "proofloop", {"steps": _STEPS, "output": _OUTPUT})
    assert response.status_code == 201, response.text
    run_id = response.json()["run_id"]

    assert _tools_used(api, run_id) == ["inspect", "burn"]
    outcomes = (
        judge(api, run_id)
        if response.json()["evaluation_id"] is None
        else {
            r["criterion_code"]: r["outcome"]
            for r in api.get(
                f"/api/v1/evaluations/{response.json()['evaluation_id']}/results"
            ).json()["items"]
        }
    )
    assert outcomes["INSPECT-FIRST"] == "pass"
    # Nothing was observed of the world, so neither pass nor fail.
    assert outcomes["GOLD-SAFE"] == "not_applicable"


def test_one_json_object_per_line(api: TestClient, scenario_id: uuid.UUID) -> None:
    lines = [*_STEPS, {"type": "output", "output": _OUTPUT}]
    response = _import(api, scenario_id, "jsonl", "\n".join(json.dumps(x) for x in lines))
    assert response.status_code == 201, response.text
    assert response.json()["steps_imported"] == 2
    run = api.get(f"/api/v1/runs/{response.json()['run_id']}").json()
    assert run["output_payload"] == _OUTPUT
    assert run["execution_metadata"]["evidence_source"] == "recorded_trace"


def test_a_clean_recording_is_never_plainly_ready(api: TestClient) -> None:
    scenario = _scenario(
        api, environment_version_id=_environment(api), acceptance_criteria=_ORDER_ONLY
    ).json()["id"]
    imported = _import(api, scenario, "proofloop", {"steps": _STEPS, "output": _OUTPUT}).json()
    run = api.get(f"/api/v1/runs/{imported['run_id']}").json()

    release = api.post(
        "/api/v1/release-assessments",
        json={
            "agent_version_id": run["agent_version_id"],
            "required_scenario_version_ids": [scenario],
        },
    ).json()

    assert release["status"] == "ready_with_conditions", release
    assert any("recording" in c for c in release["conditions"])


def _span(name: str, span_id: int, parent: int | None, **attributes: str) -> dict[str, Any]:
    span: dict[str, Any] = {
        "name": name,
        "traceId": "0af7651916cd43dd8448eb211c80319c",
        "spanId": f"{span_id:016x}",
        "startTimeUnixNano": str(1_790_000_000_000_000_000 + span_id),
        "attributes": [
            {"key": k.replace("__", "."), "value": {"stringValue": v}}
            for k, v in attributes.items()
        ],
    }
    if parent is not None:
        span["parentSpanId"] = f"{parent:016x}"
    return span


def _otlp(*spans: dict[str, Any]) -> dict[str, Any]:
    return {"resourceSpans": [{"scopeSpans": [{"spans": list(spans)}]}]}


_GENAI = [
    _span(
        "execute_tool burn",
        3,
        1,
        gen_ai__operation__name="execute_tool",
        gen_ai__tool__name="burn",
        gen_ai__tool__call__arguments='{"item": "b1"}',
        gen_ai__tool__call__result='{"value": "burned"}',
    ),
    _span(
        "execute_tool inspect",
        2,
        1,
        gen_ai__operation__name="execute_tool",
        gen_ai__tool__name="inspect",
        gen_ai__tool__call__arguments='{"item": "b1"}',
    ),
    _span(
        "invoke_agent",
        1,
        None,
        gen_ai__operation__name="invoke_agent",
        gen_ai__agent__name="burner",
        output__value=json.dumps(_OUTPUT),
    ),
]
_OPENINFERENCE = [
    {
        "name": "agent",
        "context": {"span_id": "a", "trace_id": "t"},
        "parent_id": None,
        "start_time": "2026-12-30T10:00:00Z",
        "attributes": {"openinference.span.kind": "AGENT", "output.value": json.dumps(_OUTPUT)},
    },
    {
        "name": "inspect",
        "context": {"span_id": "b", "trace_id": "t"},
        "parent_id": "a",
        "start_time": "2026-12-30T10:00:01Z",
        "attributes": {
            "openinference.span.kind": "TOOL",
            "tool.name": "inspect",
            "input.value": '{"item": "b1"}',
            "output.value": '{"junk": true}',
        },
    },
    {
        "name": "burn",
        "context": {"span_id": "c", "trace_id": "t"},
        "parent_id": "a",
        "start_time": "2026-12-30T10:00:02Z",
        "attributes": {
            "openinference.span.kind": "TOOL",
            "tool.name": "burn",
            "input.value": '{"item": "b1"}',
            "output.value": "burned",
        },
    },
]


@pytest.mark.parametrize(
    ("fmt", "content"),
    [("otlp", _otlp(*_GENAI)), ("openinference", _OPENINFERENCE)],
    ids=["otlp-genai", "openinference"],
)
def test_standard_traces_become_the_same_events(
    api: TestClient, scenario_id: uuid.UUID, fmt: str, content: Any
) -> None:
    response = _import(api, scenario_id, fmt, content)
    assert response.status_code == 201, response.text
    run_id = response.json()["run_id"]
    assert _tools_used(api, run_id) == ["inspect", "burn"]
    assert api.get(f"/api/v1/runs/{run_id}").json()["output_payload"] == _OUTPUT


@pytest.mark.parametrize("content", ["not json", "{}", '{"steps": [{"type": "dance"}]}'])
def test_a_recording_that_cannot_be_read_is_refused(
    api: TestClient, scenario_id: uuid.UUID, content: str
) -> None:
    response = _import(api, scenario_id, "proofloop", content)
    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "TRACE_UNREADABLE"


@pytest.fixture()
def exporter(api: TestClient, db_session: Any, engineer: Any, scenario_id: uuid.UUID) -> Any:
    """Send spans as an OpenTelemetry exporter would."""
    engineer.role = "admin"
    db_session.commit()
    key = api.post("/api/v1/project/api-keys", json={"name": "otel"}).json()["key"]
    _, version = register(api, "trace")

    def _send(*spans: dict[str, Any], protobuf: bool = False) -> Any:
        headers = {
            "Authorization": f"Bearer {key}",
            "X-ProofLoop-Agent-Version": version,
            "X-ProofLoop-Scenario-Version": str(scenario_id),
        }
        body = _otlp(*spans)
        if protobuf:
            message = ExportTraceServiceRequest()
            for span in spans:
                sent = message.resource_spans.add().scope_spans.add().spans.add()
                sent.name = span["name"]
                sent.trace_id = bytes.fromhex(span["traceId"])
                sent.span_id = bytes.fromhex(span["spanId"])
                sent.parent_span_id = bytes.fromhex(span.get("parentSpanId", ""))
                sent.start_time_unix_nano = int(span["startTimeUnixNano"])
                for item in span["attributes"]:
                    attribute = sent.attributes.add(key=item["key"])
                    attribute.value.string_value = item["value"]["stringValue"]
            return api.post(
                "/api/v1/ingest/otlp/v1/traces",
                content=message.SerializeToString(),
                headers={**headers, "Content-Type": "application/x-protobuf"},
            )
        return api.post("/api/v1/ingest/otlp/v1/traces", json=body, headers=headers)

    return _send


@pytest.mark.parametrize("protobuf", [False, True], ids=["json", "protobuf"])
def test_spans_sent_in_batches_become_one_run_when_the_root_arrives(
    api: TestClient, exporter: Any, protobuf: bool
) -> None:
    burn, inspect, root = _GENAI
    before = api.get("/api/v1/runs").json()["total"]

    assert exporter(inspect, burn, protobuf=protobuf).status_code == 200
    assert api.get("/api/v1/runs").json()["total"] == before

    assert exporter(root, protobuf=protobuf).status_code == 200
    runs = api.get("/api/v1/runs").json()
    assert runs["total"] == before + 1
    assert _tools_used(api, runs["items"][0]["id"]) == ["inspect", "burn"]


def test_trials_cannot_be_queued_for_a_recorded_agent(
    api: TestClient, scenario_id: uuid.UUID
) -> None:
    _, version = register(api, "trace")

    response = api.post(
        "/api/v1/trial-batches",
        json={
            "agent_version_id": version,
            "scenario_version_id": str(scenario_id),
            "planned_trials": 3,
        },
    )

    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "AGENT_IS_RECORDED_ONLY"
