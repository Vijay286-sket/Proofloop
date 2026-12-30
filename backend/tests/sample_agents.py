"""Sample trusted agent entrypoints used exclusively by unit tests."""

import time
from collections.abc import Callable
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph


def disk_agent(
    input_payload: dict[str, Any],
    *,
    tools: dict[str, Callable[..., Any]],
    config: dict[str, Any],
) -> dict[str, Any]:
    """Deterministic Custom Python test agent calling an allowed tool."""
    disk = tools["read_disk"](disk=input_payload["disk"])
    return {
        "decision": "clean_up" if disk["used"] > input_payload["limit"] else "leave",
        "used": disk["used"],
        "config_echo": config,
    }


def failing_agent(
    input_payload: dict[str, Any],
    *,
    tools: dict[str, Callable[..., Any]],
    config: dict[str, Any],
) -> dict[str, Any]:
    """Agent that raises an exception."""
    raise RuntimeError("Simulated agent failure")


def secret_leaking_exception_agent(
    input_payload: dict[str, Any],
    *,
    tools: dict[str, Callable[..., Any]],
    config: dict[str, Any],
) -> dict[str, Any]:
    """Agent that raises an exception containing a bearer token."""
    raise RuntimeError("Upstream call failed with Authorization: Bearer super-secret-jwt-token")


def non_dict_agent(
    input_payload: dict[str, Any],
    *,
    tools: dict[str, Callable[..., Any]],
    config: dict[str, Any],
) -> str:
    """Agent returning invalid non-dict output."""
    return "not-a-dict"


def nan_output_agent(
    input_payload: dict[str, Any],
    *,
    tools: dict[str, Callable[..., Any]],
    config: dict[str, Any],
) -> dict[str, Any]:
    """Agent returning non-JSON-serializable float('nan')."""
    return {"score": float("nan")}


def slow_agent_with_late_tool(
    input_payload: dict[str, Any],
    *,
    tools: dict[str, Callable[..., Any]],
    config: dict[str, Any],
) -> dict[str, Any]:
    """Agent that sleeps past soft timeout and then attempts a late tool call."""
    time.sleep(0.25)
    tools["read_disk"](disk="late")
    return {"decision": "late"}


class _DiskState(TypedDict, total=False):
    disk: str
    limit: int
    used: int
    decision: str


def build_langgraph_disk_agent(
    *,
    tools: dict[str, Callable[..., Any]],
    config: dict[str, Any],
) -> Any:
    """Build a real compiled LangGraph StateGraph using injected ToolProxy tools."""

    def _lookup_node(state: _DiskState) -> _DiskState:
        return {"used": tools["read_disk"](disk=state["disk"])["used"]}

    def _decide_node(state: _DiskState) -> _DiskState:
        decision = "clean_up" if state["used"] > state["limit"] else "leave"
        return {"decision": decision}

    builder = StateGraph(_DiskState)
    builder.add_node("lookup", _lookup_node)
    builder.add_node("decide", _decide_node)
    builder.add_edge(START, "lookup")
    builder.add_edge("lookup", "decide")
    builder.add_edge("decide", END)
    return builder.compile()


def tool_raising_agent(
    input_payload: dict[str, Any],
    *,
    tools: dict[str, Callable[..., Any]],
    config: dict[str, Any],
) -> dict[str, Any]:
    """Agent that asks about a box that does not exist, so that the tool itself fails."""
    tools["inspect"](item="missing")
    return {"decision": "ok"}
