"""Readers for trace formats. Each returns the same `Recording`.

Only what a trace states is kept. Spans that describe neither a tool call, a model reply nor the
agent itself are counted as skipped.
"""

import base64
import binascii
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

MAX_STEPS = 500


class UnreadableTraceError(ValueError):
    """The content is not a trace in the stated format."""


@dataclass
class Step:
    kind: str  # "tool_call" or "model_response"
    tool: str = ""
    arguments: dict[str, Any] = field(default_factory=dict)
    result: Any = None
    error: str | None = None
    text: str = ""
    actor: str | None = None
    at: datetime | None = None


@dataclass
class Recording:
    steps: list[Step]
    output: dict[str, Any] | None
    error: str | None = None
    skipped: int = 0


def _json(text: str) -> Any:
    try:
        return json.loads(text)
    except (json.JSONDecodeError, RecursionError) as exc:
        raise UnreadableTraceError("The content is not valid JSON.") from exc


def _maybe_json(value: Any) -> Any:
    """Traces often carry JSON inside a string. Other strings stay as they are."""
    if isinstance(value, str) and value[:1] in '{["':
        try:
            return json.loads(value)
        except (json.JSONDecodeError, RecursionError):
            return value
    return value


def _as_object(value: Any, key: str = "value") -> dict[str, Any] | None:
    value = _maybe_json(value)
    if value is None or isinstance(value, dict):
        return value
    return {key: value}


def _time(value: Any) -> datetime | None:
    try:
        if isinstance(value, str) and not value.isdigit():
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        if value:
            return datetime.fromtimestamp(int(value) / 1e9, UTC)
    except (ValueError, OverflowError, OSError, TypeError):
        return None
    return None


def _own_step(raw: Any) -> Step:
    if not isinstance(raw, dict):
        raise UnreadableTraceError("Every step must be a JSON object.")
    kind = raw.get("type")
    if kind == "tool_call":
        tool, arguments = raw.get("tool"), raw.get("arguments", {})
        if not isinstance(tool, str) or not tool or not isinstance(arguments, dict):
            raise UnreadableTraceError("A tool_call needs a 'tool' name and 'arguments' object.")
        error = raw.get("error")
        return Step(
            "tool_call",
            tool=tool,
            arguments=arguments,
            result=raw.get("result"),
            error=None if error is None else str(error),
            actor=raw.get("actor"),
            at=_time(raw.get("at")),
        )
    if kind == "model_response":
        return Step(
            "model_response",
            text=str(raw.get("text", "")),
            actor=raw.get("actor"),
            at=_time(raw.get("at")),
        )
    raise UnreadableTraceError(f"Unknown step type {kind!r}. Use tool_call or model_response.")


def _proofloop(content: str) -> Recording:
    data = _json(content)
    if not isinstance(data, dict) or not isinstance(data.get("steps"), list):
        raise UnreadableTraceError("Expected an object with a 'steps' list.")
    error = data.get("error")
    return Recording(
        steps=[_own_step(raw) for raw in data["steps"]],
        output=_as_object(data.get("output")),
        error=None if error is None else str(error),
    )


def _jsonl(content: str) -> Recording:
    recording = Recording(steps=[], output=None)
    for line in filter(str.strip, content.splitlines()):
        raw = _json(line)
        if isinstance(raw, dict) and raw.get("type") == "output":
            recording.output = _as_object(raw.get("output"))
        elif isinstance(raw, dict) and raw.get("type") == "error":
            recording.error = str(raw.get("message", "The agent failed."))
        else:
            recording.steps.append(_own_step(raw))
    if not recording.steps and recording.output is None and recording.error is None:
        raise UnreadableTraceError("The file is empty.")
    return recording


# --- OpenTelemetry (GenAI conventions) and OpenInference -----------------------------------


def _any_value(value: dict[str, Any]) -> Any:
    """Decode an OTLP AnyValue."""
    if "stringValue" in value:
        return value["stringValue"]
    if "boolValue" in value:
        return value["boolValue"]
    if "intValue" in value:
        return int(value["intValue"])
    if "doubleValue" in value:
        return value["doubleValue"]
    if "arrayValue" in value:
        return [_any_value(v) for v in value["arrayValue"].get("values", [])]
    if "kvlistValue" in value:
        return _attributes(value["kvlistValue"].get("values", []))
    return None


def _attributes(items: Any) -> dict[str, Any]:
    if isinstance(items, dict):
        return items
    return {i["key"]: _any_value(i.get("value", {})) for i in items or []}


def _hex_id(value: str) -> str:
    """OTLP/JSON uses hex ids; protobuf turned into JSON uses base64."""
    if not value or all(c in "0123456789abcdefABCDEF" for c in value):
        return value.lower()
    try:
        return base64.b64decode(value, validate=True).hex()
    except binascii.Error:
        return value


def normalize_span(raw: dict[str, Any]) -> dict[str, Any]:
    """Bring an OTLP span or an exported OpenInference span to one shape."""
    context = raw.get("context") or {}
    status = raw.get("status") or {}
    failed = str(status.get("code", raw.get("status_code", ""))) in (
        "2",
        "ERROR",
        "STATUS_CODE_ERROR",
    )
    return {
        "name": str(raw.get("name", "")),
        "trace_id": _hex_id(str(raw.get("traceId") or context.get("trace_id") or "")),
        "span_id": _hex_id(str(raw.get("spanId") or context.get("span_id") or "")),
        "parent_id": _hex_id(str(raw.get("parentSpanId") or raw.get("parent_id") or "")),
        "start": str(raw.get("startTimeUnixNano") or raw.get("start_time") or ""),
        "attributes": _attributes(raw.get("attributes")),
        "error": str(status.get("message") or "The span ended in an error.") if failed else None,
    }


def otlp_spans(data: Any) -> list[dict[str, Any]]:
    """Pull every span out of an OTLP/JSON request, or out of a flat list of spans."""
    try:
        if isinstance(data, list):
            raw = data
        else:
            raw = [
                span
                for resource in data["resourceSpans"]
                for scope in resource.get("scopeSpans", [])
                for span in scope.get("spans", [])
            ]
        return [normalize_span(span) for span in raw]
    except (KeyError, TypeError, AttributeError, ValueError) as exc:
        raise UnreadableTraceError("Expected OTLP 'resourceSpans' or a list of spans.") from exc


def _kind(attributes: dict[str, Any]) -> str:
    inference = str(attributes.get("openinference.span.kind", "")).upper()
    operation = attributes.get("gen_ai.operation.name")
    if inference == "TOOL" or operation == "execute_tool":
        return "tool"
    if inference == "LLM" or operation in ("chat", "text_completion", "generate_content"):
        return "model"
    if inference in ("AGENT", "CHAIN") or operation in ("invoke_agent", "invoke_workflow"):
        return "agent"
    return "other"


def _first(attributes: dict[str, Any], *keys: str) -> Any:
    return next((attributes[k] for k in keys if attributes.get(k) is not None), None)


def from_spans(spans: list[dict[str, Any]]) -> Recording:
    """Read tool calls, model replies and the final output from spans."""
    if not spans:
        raise UnreadableTraceError("There are no spans.")
    if len({span["trace_id"] for span in spans}) > 1:
        raise UnreadableTraceError("Send one trace at a time: these spans have several.")
    recording = Recording(steps=[], output=None)
    ids = {span["span_id"] for span in spans}
    for span in sorted(spans, key=lambda s: (len(s["start"]), s["start"])):
        attributes, kind = span["attributes"], _kind(span["attributes"])
        actor = _first(attributes, "gen_ai.agent.name", "agent.name")
        if span["parent_id"] not in ids:
            output = _first(attributes, "output.value", "gen_ai.output.messages")
            recording.output = _as_object(output)
            recording.error = span["error"]
        if kind == "tool":
            tool = _first(attributes, "gen_ai.tool.name", "tool.name") or span["name"]
            arguments = _first(attributes, "gen_ai.tool.call.arguments", "input.value")
            result = _maybe_json(_first(attributes, "gen_ai.tool.call.result", "output.value"))
            # The GenAI convention wraps a result as {"value": ...}.
            if isinstance(result, dict) and set(result) == {"value"}:
                result = result["value"]
            recording.steps.append(
                Step(
                    "tool_call",
                    tool=str(tool),
                    arguments=_as_object(arguments) or {},
                    result=result,
                    error=span["error"],
                    actor=actor,
                    at=_time(span["start"]),
                )
            )
        elif kind == "model":
            said = _first(attributes, "output.value", "gen_ai.output.messages")
            recording.steps.append(
                Step("model_response", text=str(said or ""), actor=actor, at=_time(span["start"]))
            )
        elif kind == "other":
            recording.skipped += 1
    return recording


def _spans(content: str) -> Recording:
    return from_spans(otlp_spans(_json(content)))


FORMATS = {
    "proofloop": _proofloop,
    "jsonl": _jsonl,
    "otlp": _spans,
    "openinference": _spans,
}


def parse(trace_format: str, content: str) -> Recording:
    """Read a whole recording, or say why it cannot be read."""
    recording = FORMATS[trace_format](content)
    if len(recording.steps) > MAX_STEPS:
        raise UnreadableTraceError(f"A recording may have at most {MAX_STEPS} steps.")
    return recording
