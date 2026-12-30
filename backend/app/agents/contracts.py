"""Framework-independent contracts for ProofLoop agent execution and trace capture."""

import uuid
from collections.abc import Callable, Mapping
from datetime import datetime
from types import MappingProxyType
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_serializer, field_validator

AdapterType = Literal["custom_python", "langgraph", "http", "sdk", "trace"]
EventType = Literal[
    "agent_started",
    "agent_input_received",
    "tool_selected",
    "tool_result",
    "graph_node_completed",
    "model_response",
    "agent_output",
    "execution_error",
    "agent_completed",
]
ExecutionStatus = Literal["completed", "failed", "timed_out"]


class AgentExecutionInput(BaseModel):
    """Normalized input delivered to any ProofLoop agent adapter."""

    input_payload: dict[str, Any] = Field(default_factory=dict)
    business_context: dict[str, Any] = Field(default_factory=dict)


class AgentExecutionContext(BaseModel):
    """Execution context, limits, and injected tools for a single run."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    agent_id: uuid.UUID
    agent_version_id: uuid.UUID
    version_label: str
    entrypoint: str
    timeout_seconds: float = Field(default=10.0, gt=0.0, le=600.0)
    max_payload_bytes: int = Field(default=32768, ge=1024, le=1048576)
    allowed_tools: tuple[str, ...] = ()
    tools: dict[str, Callable[..., Any]] = Field(default_factory=dict, exclude=True)
    # Reads the state of the world, so each tool result can say what changed.
    snapshot: Callable[[], dict[str, Any]] | None = Field(default=None, exclude=True)
    config_snapshot: dict[str, Any] = Field(default_factory=dict)
    run_id: uuid.UUID | None = None
    # Given to agents that run elsewhere, which cannot read the Python tools.
    tool_definitions: list[dict[str, Any]] = Field(default_factory=list)
    signing_key: str = Field(default="", repr=False, exclude=True)


def freeze_payload_value(value: Any) -> Any:
    """Recursively freeze dicts to MappingProxyType and lists to tuples."""
    if isinstance(value, Mapping):
        return MappingProxyType({str(k): freeze_payload_value(v) for k, v in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(freeze_payload_value(item) for item in value)
    return value


def unfreeze_payload_value(value: Any) -> Any:
    """Recursively convert frozen MappingProxyType/tuple structures to plain dict/list."""
    if isinstance(value, Mapping):
        return {str(k): unfreeze_payload_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [unfreeze_payload_value(item) for item in value]
    return value


class AdapterEvent(BaseModel):
    """Normalized observable execution event (never captures hidden chain-of-thought)."""

    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    sequence_no: int = Field(ge=1)
    event_type: EventType
    source_framework: str
    # Which agent acted, or None when the framework does not say.
    actor: str | None = None
    payload: Mapping[str, Any] = Field(default_factory=lambda: MappingProxyType({}))
    observed_at: datetime

    @field_validator("payload", mode="before")
    @classmethod
    def freeze_payload(cls, value: Any) -> Mapping[str, Any]:
        """Recursively freeze incoming payload so neither top-level nor nested data is mutable."""
        if value is None:
            return MappingProxyType({})
        if not isinstance(value, Mapping):
            raise ValueError("Event payload must be a mapping.")
        return freeze_payload_value(value)

    @field_serializer("payload")
    def serialize_payload(self, value: Mapping[str, Any]) -> dict[str, Any]:
        """Serialize frozen payload back into plain JSON-compatible dicts and lists."""
        return unfreeze_payload_value(value)


class AdapterError(BaseModel):
    """Normalized execution error representation."""

    code: str
    message: str
    error_type: str
    is_timeout: bool = False
    details: dict[str, Any] | None = None
    # The model provider failed, so the run says nothing about the agent.
    provider_outage: bool = False


class ExecutionMetadata(BaseModel):
    """Honest execution telemetry including soft-timeout and unsupported fields."""

    adapter_type: str
    entrypoint: str
    duration_ms: float
    timed_out: bool = False
    may_still_be_running: bool = False
    late_events_dropped: int = 0
    unsupported_fields: list[str] = Field(default_factory=list)


class AgentExecutionResult(BaseModel):
    """Normalized outcome returned by every ProofLoop agent adapter."""

    status: ExecutionStatus
    output_payload: dict[str, Any] | None = None
    events: list[AdapterEvent] = Field(default_factory=list)
    error: AdapterError | None = None
    metadata: ExecutionMetadata
