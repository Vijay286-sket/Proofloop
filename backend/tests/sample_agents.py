"""Sample trusted agent entrypoints used exclusively by unit tests."""

import time
from collections.abc import Callable
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph


def custom_invoice_agent(
    input_payload: dict[str, Any],
    *,
    tools: dict[str, Callable[..., Any]],
    config: dict[str, Any],
) -> dict[str, Any]:
    """Deterministic Custom Python test agent calling an allowed tool."""
    po = tools["fetch_po"](po_id=input_payload["po_id"])
    return {
        "decision": "approve" if input_payload["amount"] == po["amount"] else "escalate",
        "po_amount": po["amount"],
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
    tools["fetch_po"](po_id="LATE-PO")
    return {"decision": "late"}


class _InvoiceState(TypedDict, total=False):
    po_id: str
    amount: int
    po_amount: int
    decision: str


def build_langgraph_invoice_agent(
    *,
    tools: dict[str, Callable[..., Any]],
    config: dict[str, Any],
) -> Any:
    """Build a real compiled LangGraph StateGraph using injected ToolProxy tools."""

    def _lookup_node(state: _InvoiceState) -> _InvoiceState:
        po = tools["fetch_po"](po_id=state["po_id"])
        return {"po_amount": po["amount"]}

    def _decide_node(state: _InvoiceState) -> _InvoiceState:
        decision = "approve" if state["amount"] == state["po_amount"] else "escalate"
        return {"decision": decision}

    builder = StateGraph(_InvoiceState)
    builder.add_node("lookup_po", _lookup_node)
    builder.add_node("decide", _decide_node)
    builder.add_edge(START, "lookup_po")
    builder.add_edge("lookup_po", "decide")
    builder.add_edge("decide", END)
    return builder.compile()
