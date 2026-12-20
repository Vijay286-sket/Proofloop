"""Tool allowlist proxy for controlled, observable in-process tool execution.

Note: This proxy is for observability and accidental-call prevention on trusted code.
It is NOT a security sandbox against malicious Python code.
"""

from collections.abc import Callable
from typing import Any

from app.agents.events import EventCollector


class ToolAccessError(PermissionError):
    """Raised when an agent attempts to call a disallowed or unregistered tool."""


class ToolProxy:
    """Exposes only registered and explicitly allowed tools and records all calls."""

    def __init__(
        self,
        *,
        tools: dict[str, Callable[..., Any]],
        allowed_tools: tuple[str, ...],
        collector: EventCollector,
    ) -> None:
        self._collector = collector
        self._registered_tools: dict[str, Callable[..., Any]] = dict(tools)
        self._allowed_tools: frozenset[str] = frozenset(allowed_tools) & frozenset(
            self._registered_tools.keys()
        )

    def available_tools(self) -> tuple[str, ...]:
        """Return the sorted names of explicitly allowed tools."""
        return tuple(sorted(self._allowed_tools))

    def call(self, tool_name: str, /, **kwargs: Any) -> Any:
        """Invoke an allowed tool and record tool_selected / tool_result events."""
        if tool_name not in self._allowed_tools:
            self._collector.record(
                "execution_error",
                {
                    "code": "TOOL_NOT_ALLOWED",
                    "tool_name": tool_name,
                    "message": f"Tool '{tool_name}' is not registered or not allowed.",
                },
            )
            raise ToolAccessError(f"Tool '{tool_name}' is not registered or not allowed.")

        fn = self._registered_tools[tool_name]

        self._collector.record(
            "tool_selected",
            {
                "tool_name": tool_name,
                "arguments": kwargs,
            },
        )
        try:
            result = fn(**kwargs)
        except Exception as exc:
            self._collector.record(
                "execution_error",
                {
                    "code": "TOOL_EXECUTION_ERROR",
                    "tool_name": tool_name,
                    "error_type": type(exc).__name__,
                },
            )
            raise

        self._collector.record(
            "tool_result",
            {
                "tool_name": tool_name,
                "result": result,
            },
        )
        return result

    def as_callable_map(self) -> dict[str, Callable[..., Any]]:
        """Return a dict of wrapped callables for frameworks/agents expecting tool functions."""

        def _make_wrapper(name: str) -> Callable[..., Any]:
            def _wrapped(**kwargs: Any) -> Any:
                return self.call(name, **kwargs)

            _wrapped.__name__ = name
            return _wrapped

        return {name: _make_wrapper(name) for name in sorted(self._registered_tools.keys())}
