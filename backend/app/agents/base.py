"""Base adapter with soft-timeout handling, thread-safe tracing, and output validation."""

import importlib
import json
import re
import time
from abc import ABC, abstractmethod
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeoutError
from typing import Any

from app.agents.contracts import (
    AdapterError,
    AgentExecutionContext,
    AgentExecutionInput,
    AgentExecutionResult,
    ExecutionMetadata,
)
from app.agents.events import EventCollector
from app.agents.redaction import (
    redact_sensitive_data,
    sanitize_error_message,
    sanitize_trace_payload,
)
from app.agents.tool_proxy import ToolProxy

# Bad key, no credit, blocked, timed out, rate limited.
_OUTAGE_STATUS_CODES = frozenset({401, 402, 403, 408, 429})
# Raised by httpx and the OpenRouter client. Matched by name to avoid depending on either.
_NETWORK_FAILURES = frozenset({"TransportError", "NoResponseError"})

_ENTRYPOINT_PATTERN = re.compile(
    r"^[a-zA-Z_][a-zA-Z0-9_]*(\.[a-zA-Z_][a-zA-Z0-9_]*)*:[a-zA-Z_][a-zA-Z0-9_]*$"
)


class EntrypointValidationError(ValueError):
    """Raised when an agent entrypoint fails structure or prefix allowlist checks."""


def _matches_prefix(module_path: str, prefix: str) -> bool:
    cleaned_prefix = prefix.strip()
    if not cleaned_prefix:
        return False
    if cleaned_prefix.endswith("."):
        return module_path.startswith(cleaned_prefix)
    return module_path == cleaned_prefix or module_path.startswith(f"{cleaned_prefix}.")


def validate_entrypoint_format(entrypoint: str, *, allowed_prefixes: list[str]) -> tuple[str, str]:
    """Validate module:attribute format and trusted module prefix before importing."""
    cleaned = entrypoint.strip()
    if not _ENTRYPOINT_PATTERN.match(cleaned):
        raise EntrypointValidationError(
            "Entrypoint must match 'package.module:callable_name' without file paths."
        )
    module_path, attr_name = cleaned.split(":", 1)
    if not any(_matches_prefix(module_path, prefix) for prefix in allowed_prefixes):
        raise EntrypointValidationError(
            "Entrypoint module is not within an approved trusted module prefix."
        )
    return module_path, attr_name


def load_trusted_entrypoint(entrypoint: str, *, allowed_prefixes: list[str]) -> Any:
    """Validate and import a trusted in-process agent entrypoint."""
    module_path, attr_name = validate_entrypoint_format(
        entrypoint,
        allowed_prefixes=allowed_prefixes,
    )
    module = importlib.import_module(module_path)
    if not hasattr(module, attr_name):
        raise EntrypointValidationError(
            f"Entrypoint attribute '{attr_name}' not found in '{module_path}'."
        )
    return getattr(module, attr_name)


def is_provider_outage(exc: BaseException) -> bool:
    """Tell a failing model provider apart from a failing agent.

    Looks through the chain of causes for a network failure, or an HTTP error that the agent
    could not have prevented. A rejected request (such as 400) still counts against the agent.
    """
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        response = getattr(current, "response", None)
        code = getattr(current, "status_code", None) or getattr(response, "status_code", None)
        if isinstance(code, int):
            if code in _OUTAGE_STATUS_CODES or code >= 500:
                return True
        elif _NETWORK_FAILURES & {cls.__name__ for cls in type(current).__mro__}:
            return True
        current = current.__cause__ or current.__context__
    return False


class BaseAgentAdapter(ABC):
    """Abstract base class enforcing normalized contracts and soft-timeout semantics."""

    adapter_type: str
    unsupported_fields: list[str] = []

    def __init__(self, *, allowed_entrypoint_prefixes: list[str]) -> None:
        self._allowed_prefixes = list(allowed_entrypoint_prefixes)

    def current_actor(self) -> str | None:
        """Name the agent acting right now, or None when the framework does not say."""
        return None

    def is_outage(self, exc: BaseException) -> bool:
        """Tell whether a failure says nothing about the agent."""
        return is_provider_outage(exc)

    def _load_target(self, context: AgentExecutionContext) -> Any:
        """Find what will be run."""
        return load_trusted_entrypoint(context.entrypoint, allowed_prefixes=self._allowed_prefixes)

    @abstractmethod
    def _run_framework(
        self,
        *,
        target: Any,
        agent_input: AgentExecutionInput,
        context: AgentExecutionContext,
        proxy: ToolProxy,
        collector: EventCollector,
    ) -> Any:
        """Execute the framework-specific agent and return raw output."""

    def execute(
        self,
        agent_input: AgentExecutionInput,
        context: AgentExecutionContext,
    ) -> AgentExecutionResult:
        """Execute an agent with soft timeout, thread-safe trace capture, and redaction."""
        collector = EventCollector(
            source_framework=self.adapter_type,
            max_payload_bytes=context.max_payload_bytes,
        )
        proxy = ToolProxy(
            tools=context.tools,
            allowed_tools=context.allowed_tools,
            collector=collector,
            snapshot=context.snapshot,
            current_actor=self.current_actor,
        )

        collector.record(
            "agent_started",
            {
                "agent_id": str(context.agent_id),
                "agent_version_id": str(context.agent_version_id),
                "version_label": context.version_label,
                "adapter_type": self.adapter_type,
            },
        )
        collector.record(
            "agent_input_received",
            {
                "input_payload": agent_input.input_payload,
                "business_context": agent_input.business_context,
            },
        )

        start = time.perf_counter()
        try:
            target = self._load_target(context)
        except Exception as exc:
            duration_ms = round((time.perf_counter() - start) * 1000, 2)
            safe_message = sanitize_error_message(str(exc))
            collector.record(
                "execution_error",
                {
                    "code": "ENTRYPOINT_LOAD_ERROR",
                    "error_type": type(exc).__name__,
                    "message": safe_message,
                },
            )
            events, late_dropped = collector.finalize()
            return AgentExecutionResult(
                status="failed",
                output_payload=None,
                events=events,
                error=AdapterError(
                    code="ENTRYPOINT_LOAD_ERROR",
                    message=safe_message,
                    error_type=type(exc).__name__,
                ),
                metadata=ExecutionMetadata(
                    adapter_type=self.adapter_type,
                    entrypoint=context.entrypoint,
                    duration_ms=duration_ms,
                    late_events_dropped=late_dropped,
                    unsupported_fields=list(self.unsupported_fields),
                ),
            )

        # Do NOT use `with ThreadPoolExecutor(...)` here: __exit__ calls shutdown(wait=True),
        # which would block on a timed-out thread instead of returning on soft timeout.
        executor = ThreadPoolExecutor(max_workers=1)
        future = executor.submit(
            self._run_framework,
            target=target,
            agent_input=agent_input,
            context=context,
            proxy=proxy,
            collector=collector,
        )

        try:
            raw_output = future.result(timeout=context.timeout_seconds)
        except FuturesTimeoutError:
            executor.shutdown(wait=False, cancel_futures=True)
            duration_ms = round((time.perf_counter() - start) * 1000, 2)
            collector.record(
                "execution_error",
                {
                    "code": "EXECUTION_TIMEOUT",
                    "soft_timeout": True,
                    "timeout_seconds": context.timeout_seconds,
                },
            )
            events, late_dropped = collector.finalize()
            return AgentExecutionResult(
                status="timed_out",
                output_payload=None,
                events=events,
                error=AdapterError(
                    code="EXECUTION_TIMEOUT",
                    message=f"Execution exceeded soft timeout of {context.timeout_seconds}s.",
                    error_type="TimeoutError",
                    is_timeout=True,
                    details={"may_still_be_running": True},
                ),
                metadata=ExecutionMetadata(
                    adapter_type=self.adapter_type,
                    entrypoint=context.entrypoint,
                    duration_ms=duration_ms,
                    timed_out=True,
                    may_still_be_running=True,
                    late_events_dropped=late_dropped,
                    unsupported_fields=list(self.unsupported_fields),
                ),
            )
        except Exception as exc:
            executor.shutdown(wait=False)
            duration_ms = round((time.perf_counter() - start) * 1000, 2)
            safe_message = sanitize_error_message(str(exc))
            collector.record(
                "execution_error",
                {
                    "code": "AGENT_EXECUTION_ERROR",
                    "error_type": type(exc).__name__,
                    "message": safe_message,
                },
            )
            events, late_dropped = collector.finalize()
            return AgentExecutionResult(
                status="failed",
                output_payload=None,
                events=events,
                error=AdapterError(
                    code="AGENT_EXECUTION_ERROR",
                    message=safe_message,
                    error_type=type(exc).__name__,
                    provider_outage=self.is_outage(exc),
                ),
                metadata=ExecutionMetadata(
                    adapter_type=self.adapter_type,
                    entrypoint=context.entrypoint,
                    duration_ms=duration_ms,
                    late_events_dropped=late_dropped,
                    unsupported_fields=list(self.unsupported_fields),
                ),
            )

        executor.shutdown(wait=False)
        duration_ms = round((time.perf_counter() - start) * 1000, 2)

        if not isinstance(raw_output, dict):
            collector.record(
                "execution_error",
                {
                    "code": "INVALID_OUTPUT_FORMAT",
                    "actual_type": type(raw_output).__name__,
                },
            )
            events, late_dropped = collector.finalize()
            return AgentExecutionResult(
                status="failed",
                output_payload=None,
                events=events,
                error=AdapterError(
                    code="INVALID_OUTPUT_FORMAT",
                    message="Agent output must be a dictionary.",
                    error_type="TypeError",
                    details={"actual_type": type(raw_output).__name__},
                ),
                metadata=ExecutionMetadata(
                    adapter_type=self.adapter_type,
                    entrypoint=context.entrypoint,
                    duration_ms=duration_ms,
                    late_events_dropped=late_dropped,
                    unsupported_fields=list(self.unsupported_fields),
                ),
            )

        try:
            json.dumps(redact_sensitive_data(raw_output), allow_nan=False)
        except (TypeError, ValueError) as exc:
            collector.record(
                "execution_error",
                {
                    "code": "NON_SERIALIZABLE_OUTPUT",
                    "error_type": type(exc).__name__,
                },
            )
            events, late_dropped = collector.finalize()
            return AgentExecutionResult(
                status="failed",
                output_payload=None,
                events=events,
                error=AdapterError(
                    code="NON_SERIALIZABLE_OUTPUT",
                    message="Agent output must be JSON-serializable.",
                    error_type=type(exc).__name__,
                ),
                metadata=ExecutionMetadata(
                    adapter_type=self.adapter_type,
                    entrypoint=context.entrypoint,
                    duration_ms=duration_ms,
                    late_events_dropped=late_dropped,
                    unsupported_fields=list(self.unsupported_fields),
                ),
            )

        normalized_output = sanitize_trace_payload(
            raw_output,
            max_bytes=context.max_payload_bytes,
        )
        collector.record("agent_output", {"output_payload": normalized_output})
        collector.record("agent_completed", {"status": "completed"})
        events, late_dropped = collector.finalize()

        return AgentExecutionResult(
            status="completed",
            output_payload=normalized_output,
            events=events,
            error=None,
            metadata=ExecutionMetadata(
                adapter_type=self.adapter_type,
                entrypoint=context.entrypoint,
                duration_ms=duration_ms,
                late_events_dropped=late_dropped,
                unsupported_fields=list(self.unsupported_fields),
            ),
        )
