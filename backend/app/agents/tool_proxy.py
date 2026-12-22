"""Tool allowlist proxy for controlled, observable in-process tool execution.

Note: This proxy is for observability and accidental-call prevention on trusted code.
It is NOT a security sandbox against malicious Python code.
"""

import threading
import uuid
from collections.abc import Callable
from typing import Any

from app.agents.events import EventCollector
from app.agents.redaction import sanitize_trace_payload


class ToolAccessError(PermissionError):
    """Raised when an agent attempts to call a disallowed or unregistered tool."""


class ToolArgumentsError(ValueError):
    """Raised when arguments do not match a tool's schema. Nothing was changed."""


def describe_changes(before: Any, after: Any, path: str = "") -> list[dict[str, Any]]:
    """List what differs between two states, down to the smallest changed value."""
    if isinstance(before, dict) and isinstance(after, dict):
        changes: list[dict[str, Any]] = []
        for key in sorted(before.keys() | after.keys()):
            where = f"{path}.{key}" if path else str(key)
            if key not in after:
                changes.append(
                    {"path": where, "before": before[key], "after": None, "change": "removed"}
                )
            elif key not in before:
                changes.append(
                    {"path": where, "before": None, "after": after[key], "change": "added"}
                )
            else:
                changes.extend(describe_changes(before[key], after[key], where))
        return changes
    # Compare types too: in Python, True == 1.
    if type(before) is type(after) and before == after:
        return []
    return [{"path": path, "before": before, "after": after, "change": "changed"}]


class ToolProxy:
    """Exposes only registered and explicitly allowed tools and records all calls."""

    def __init__(
        self,
        *,
        tools: dict[str, Callable[..., Any]],
        allowed_tools: tuple[str, ...],
        collector: EventCollector,
        snapshot: Callable[[], dict[str, Any]] | None = None,
        current_actor: Callable[[], str | None] = lambda: None,
    ) -> None:
        self._collector = collector
        self._registered_tools: dict[str, Callable[..., Any]] = dict(tools)
        self._allowed_tools: frozenset[str] = frozenset(allowed_tools) & frozenset(
            self._registered_tools.keys()
        )
        self._snapshot = snapshot
        self._current_actor = current_actor
        # One call at a time, so a change is always blamed on the right call.
        self._lock = threading.RLock()

    def available_tools(self) -> tuple[str, ...]:
        """Return the sorted names of explicitly allowed tools."""
        return tuple(sorted(self._allowed_tools))

    def _fit(self, name: str, value: Any) -> Any:
        """Shorten one large field.

        An oversized event payload is replaced by a preview, which would drop the tool name and
        error code. Limiting each large field keeps the rest of the event readable.
        """
        limit = self._collector.max_payload_bytes // 3
        bounded = sanitize_trace_payload({name: value}, max_bytes=limit)
        return bounded[name] if name in bounded else bounded

    def call(self, tool_name: str, /, **kwargs: Any) -> Any:
        """Invoke an allowed tool and record tool_selected / tool_result events."""
        actor = self._current_actor()
        call_id = uuid.uuid4().hex
        about = {"tool_name": tool_name, "call_id": call_id}
        arguments = self._fit("arguments", kwargs)

        if tool_name not in self._allowed_tools:
            message = f"Tool '{tool_name}' is not registered or not allowed."
            self._collector.record(
                "execution_error",
                {**about, "code": "TOOL_NOT_ALLOWED", "arguments": arguments, "message": message},
                actor=actor,
            )
            raise ToolAccessError(message)

        with self._lock:
            before = self._snapshot() if self._snapshot else None
            self._collector.record("tool_selected", {**about, "arguments": arguments}, actor=actor)
            try:
                result = self._registered_tools[tool_name](**kwargs)
            except Exception as exc:
                invalid = isinstance(exc, ToolArgumentsError)
                self._collector.record(
                    "execution_error",
                    {
                        **about,
                        "code": "TOOL_ARGUMENTS_INVALID" if invalid else "TOOL_EXECUTION_ERROR",
                        "error_type": type(exc).__name__,
                        **self._changes_since(before),
                    },
                    actor=actor,
                )
                raise
            self._collector.record(
                "tool_result",
                {**about, "result": self._fit("result", result), **self._changes_since(before)},
                actor=actor,
            )
            return result

    def _changes_since(self, before: dict[str, Any] | None) -> dict[str, Any]:
        if self._snapshot is None or before is None:
            return {}
        changes = describe_changes(before, self._snapshot())
        return {"state_changes": self._fit("state_changes", changes)}

    def as_callable_map(self) -> dict[str, Callable[..., Any]]:
        """Return a dict of wrapped callables for frameworks/agents expecting tool functions."""

        def _make_wrapper(name: str) -> Callable[..., Any]:
            def _wrapped(**kwargs: Any) -> Any:
                return self.call(name, **kwargs)

            _wrapped.__name__ = name
            return _wrapped

        return {name: _make_wrapper(name) for name in sorted(self._registered_tools.keys())}
