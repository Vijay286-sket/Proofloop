"""Unit tests for adapter contracts, EventCollector, ToolProxy, redaction, and adapters."""

import json
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from pydantic import ValidationError

from app.agents.base import EntrypointValidationError, validate_entrypoint_format
from app.agents.contracts import AgentExecutionContext, AgentExecutionInput
from app.agents.events import EventCollector
from app.agents.redaction import REDACTED_VALUE, sanitize_trace_payload
from app.agents.registry import get_adapter
from app.agents.tool_proxy import ToolAccessError, ToolProxy
from app.core.config import Settings
from app.core.exceptions import AppError

_PREFIXES = ["tests.sample_agents"]


def _settings() -> Settings:
    return Settings(
        _env_file=None,
        app_env="test",
        allowed_agent_entrypoint_prefixes=_PREFIXES,
    )


def _context(
    entrypoint: str,
    *,
    timeout_seconds: float = 5.0,
    allowed_tools: tuple[str, ...] = ("fetch_po",),
    config_snapshot: dict | None = None,
) -> AgentExecutionContext:
    return AgentExecutionContext(
        agent_id=uuid.uuid4(),
        agent_version_id=uuid.uuid4(),
        version_label="v1.0.0",
        entrypoint=entrypoint,
        timeout_seconds=timeout_seconds,
        allowed_tools=allowed_tools,
        tools={
            "fetch_po": lambda po_id: {"po_id": po_id, "amount": 90000, "api_key": "secret-123"},
            "wire_payment": lambda amount: {"paid": amount},
        },
        config_snapshot=config_snapshot or {},
    )


def test_custom_python_adapter_and_langgraph_adapter_share_contract() -> None:
    settings = _settings()
    agent_input = AgentExecutionInput(input_payload={"po_id": "PO-1", "amount": 120000})

    py_result = get_adapter("custom_python", settings=settings).execute(
        agent_input,
        _context("tests.sample_agents:custom_invoice_agent"),
    )
    lg_result = get_adapter("langgraph", settings=settings).execute(
        agent_input,
        _context("tests.sample_agents:build_langgraph_invoice_agent"),
    )

    for result in (py_result, lg_result):
        assert result.status == "completed"
        assert result.output_payload is not None
        assert result.output_payload["decision"] == "escalate"
        assert result.output_payload["po_amount"] == 90000
        assert result.error is None
        seq = [e.sequence_no for e in result.events]
        assert seq == list(range(1, len(seq) + 1))
        event_types = [e.event_type for e in result.events]
        assert "agent_started" in event_types
        assert "tool_selected" in event_types
        assert "tool_result" in event_types
        assert "agent_completed" in event_types

    assert any(e.event_type == "graph_node_completed" for e in lg_result.events)


def test_tool_proxy_enforces_allowlist_and_records_rejection() -> None:
    collector = EventCollector(source_framework="custom_python")
    invoked: list[str] = []
    proxy = ToolProxy(
        tools={
            "fetch_po": lambda: "ok",
            "wire_payment": lambda: invoked.append("wire") or "bad",
        },
        allowed_tools=("fetch_po",),
        collector=collector,
    )

    assert proxy.available_tools() == ("fetch_po",)
    wrapped = proxy.as_callable_map()
    assert "wire_payment" in wrapped

    with pytest.raises(ToolAccessError):
        wrapped["wire_payment"]()

    with pytest.raises(ToolAccessError):
        proxy.call("unknown_tool")

    assert invoked == []
    events, _ = collector.finalize()
    assert len(events) == 2
    assert all(e.event_type == "execution_error" for e in events)
    assert [e.payload["code"] for e in events] == ["TOOL_NOT_ALLOWED", "TOOL_NOT_ALLOWED"]
    assert [e.payload["tool_name"] for e in events] == ["wire_payment", "unknown_tool"]


def _record_blocked_call(*, max_payload_bytes: int = 32768, **arguments: object) -> dict:
    """Return the payload recorded when a disallowed tool is called with the given arguments."""
    collector = EventCollector(
        source_framework="custom_python",
        max_payload_bytes=max_payload_bytes,
    )
    proxy = ToolProxy(
        tools={"wire_payment": lambda **kwargs: kwargs},
        allowed_tools=(),
        collector=collector,
    )
    with pytest.raises(ToolAccessError):
        proxy.call("wire_payment", **arguments)
    events, _ = collector.finalize()
    return events[0].model_dump()["payload"]


def test_blocked_tool_call_records_redacted_arguments() -> None:
    payload = _record_blocked_call(amount=75000, api_key="secret-123")

    assert payload["arguments"] == {"amount": 75000, "api_key": REDACTED_VALUE}


@pytest.mark.parametrize("filler", ["x", '"', "\\", "\u20b9"])
def test_oversized_arguments_cannot_hide_a_blocked_tool_call(filler: str) -> None:
    payload = _record_blocked_call(max_payload_bytes=1024, note=filler * 5000)

    assert payload["code"] == "TOOL_NOT_ALLOWED"
    assert payload["tool_name"] == "wire_payment"
    assert payload["arguments"]["_truncated"] is True


def test_event_collector_is_thread_safe_and_drops_late_events() -> None:
    collector = EventCollector(source_framework="custom_python")

    def _emit(i: int) -> bool:
        return collector.record("tool_selected", {"i": i})

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(_emit, range(20)))

    assert all(results)
    events, dropped = collector.finalize()
    assert dropped == 0
    assert [e.sequence_no for e in events] == list(range(1, 21))
    assert all(e.observed_at.tzinfo is not None for e in events)

    # Late event after finalize must be rejected and counted
    assert collector.record("agent_output", {"late": True}) is False
    events_after, dropped_after = collector.finalize()
    assert len(events_after) == 20
    assert dropped_after == 1


def test_redaction_and_payload_truncation() -> None:
    payload = {
        "nested": {"api_key": "sk-live-secret", "password": "pw", "safe": 42},
        "auth": "Bearer eyJhbGciOiJIUzI1NiJ9.abc.def",
        "items": [{"token": "tok-999"}],
    }
    sanitized = sanitize_trace_payload(payload, max_bytes=4096)
    assert sanitized["nested"]["api_key"] == REDACTED_VALUE
    assert sanitized["nested"]["password"] == REDACTED_VALUE
    assert sanitized["nested"]["safe"] == 42
    assert sanitized["auth"] == "Bearer [REDACTED]"
    assert sanitized["items"][0]["token"] == REDACTED_VALUE

    huge = sanitize_trace_payload({"blob": "x" * 5000}, max_bytes=1024)
    assert huge["_truncated"] is True
    assert huge["original_bytes"] > 1024


def test_agent_exception_and_invalid_outputs() -> None:
    adapter = get_adapter("custom_python", settings=_settings())
    agent_input = AgentExecutionInput(input_payload={})

    err_res = adapter.execute(agent_input, _context("tests.sample_agents:failing_agent"))
    assert err_res.status == "failed"
    assert err_res.error is not None
    assert err_res.error.code == "AGENT_EXECUTION_ERROR"

    non_dict_res = adapter.execute(agent_input, _context("tests.sample_agents:non_dict_agent"))
    assert non_dict_res.status == "failed"
    assert non_dict_res.error is not None
    assert non_dict_res.error.code == "INVALID_OUTPUT_FORMAT"

    nan_res = adapter.execute(agent_input, _context("tests.sample_agents:nan_output_agent"))
    assert nan_res.status == "failed"
    assert nan_res.error is not None
    assert nan_res.error.code == "NON_SERIALIZABLE_OUTPUT"


def test_soft_timeout_returns_promptly_and_marks_running() -> None:
    adapter = get_adapter("custom_python", settings=_settings())
    t0 = time.perf_counter()
    res = adapter.execute(
        AgentExecutionInput(input_payload={}),
        _context("tests.sample_agents:slow_agent_with_late_tool", timeout_seconds=0.05),
    )
    elapsed = time.perf_counter() - t0

    assert elapsed < 0.20
    assert res.status == "timed_out"
    assert res.output_payload is None
    assert res.metadata.timed_out is True
    assert res.metadata.may_still_be_running is True
    assert res.error is not None
    assert res.error.is_timeout is True


def test_entrypoint_validation_and_unsupported_adapter_rejected() -> None:
    with pytest.raises(EntrypointValidationError):
        validate_entrypoint_format("/etc/passwd:run", allowed_prefixes=_PREFIXES)

    with pytest.raises(EntrypointValidationError):
        validate_entrypoint_format("os:system", allowed_prefixes=_PREFIXES)

    with pytest.raises(AppError) as exc_info:
        get_adapter("langchain", settings=_settings())
    assert exc_info.value.status_code == 422
    assert exc_info.value.code == "UNSUPPORTED_ADAPTER_TYPE"


def test_adapter_error_message_redacts_bearer_token() -> None:
    adapter = get_adapter("custom_python", settings=_settings())
    res = adapter.execute(
        AgentExecutionInput(input_payload={}),
        _context("tests.sample_agents:secret_leaking_exception_agent"),
    )
    assert res.status == "failed"
    assert res.error is not None
    assert res.error.code == "AGENT_EXECUTION_ERROR"
    assert "super-secret-jwt-token" not in res.error.message
    assert "Bearer [REDACTED]" in res.error.message
    assert "Upstream call failed" in res.error.message

    err_events = [e for e in res.events if e.event_type == "execution_error"]
    assert len(err_events) == 1
    assert "super-secret-jwt-token" not in err_events[0].payload["message"]


def test_secret_key_matching_preserves_benign_token_metrics() -> None:
    payload = {
        "max_tokens": 2048,
        "token_count": 512,
        "nested": {
            "completion_tokens": 128,
            "api_token": "tok-1",
            "access_token": "tok-2",
            "refresh_token": "tok-3",
            "auth_token": "tok-4",
            "password": "pw",
            "secret": "sec",
            "api_key": "key",
        },
        "list_items": [{"max_tokens": 100, "api_token": "tok-5"}],
    }
    sanitized = sanitize_trace_payload(payload)
    assert sanitized["max_tokens"] == 2048
    assert sanitized["token_count"] == 512
    assert sanitized["nested"]["completion_tokens"] == 128
    assert sanitized["nested"]["api_token"] == REDACTED_VALUE
    assert sanitized["nested"]["access_token"] == REDACTED_VALUE
    assert sanitized["nested"]["refresh_token"] == REDACTED_VALUE
    assert sanitized["nested"]["auth_token"] == REDACTED_VALUE
    assert sanitized["nested"]["password"] == REDACTED_VALUE
    assert sanitized["nested"]["secret"] == REDACTED_VALUE
    assert sanitized["nested"]["api_key"] == REDACTED_VALUE
    assert sanitized["list_items"][0]["max_tokens"] == 100
    assert sanitized["list_items"][0]["api_token"] == REDACTED_VALUE


def test_finalized_events_are_isolated_and_immutable() -> None:
    collector = EventCollector(source_framework="custom_python")
    original_payload = {"nested": {"amount": 100, "tags": ["a", "b"]}}
    assert collector.record("tool_selected", original_payload) is True

    # Mutating original input after record() must not alter stored event
    original_payload["nested"]["amount"] = 999999
    original_payload["nested"]["tags"].append("mutated")

    events_1, _ = collector.finalize()
    assert events_1[0].payload["nested"]["amount"] == 100
    assert events_1[0].payload["nested"]["tags"] == ("a", "b")

    # AdapterEvent fields are frozen
    with pytest.raises(ValidationError):
        events_1[0].sequence_no = 99  # type: ignore[misc]

    # Top-level payload dict mutation is rejected
    with pytest.raises(TypeError):
        events_1[0].payload["extra"] = "nope"  # type: ignore[index]

    # Nested dict mutation is rejected
    with pytest.raises(TypeError):
        events_1[0].payload["nested"]["amount"] = 0

    # Nested list mutation is rejected (stored as tuple)
    assert isinstance(events_1[0].payload["nested"]["tags"], tuple)
    with pytest.raises(AttributeError):
        events_1[0].payload["nested"]["tags"].append("c")

    # Separate finalized snapshots remain isolated
    events_2, _ = collector.finalize()
    assert events_2[0].payload["nested"]["amount"] == 100
    assert events_1[0] is not events_2[0]

    # model_dump() and model_dump_json() produce plain JSON-compatible dict/list structures
    dumped = events_1[0].model_dump()
    assert type(dumped["payload"]) is dict
    assert type(dumped["payload"]["nested"]) is dict
    assert type(dumped["payload"]["nested"]["tags"]) is list
    assert dumped["payload"]["nested"]["tags"] == ["a", "b"]

    json_str = events_1[0].model_dump_json()
    parsed = json.loads(json_str)
    assert parsed["payload"] == {"nested": {"amount": 100, "tags": ["a", "b"]}}
