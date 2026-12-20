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


def phase6_custom_invoice_runner(
    input_payload: dict[str, Any],
    *,
    tools: dict[str, Callable[..., Any]],
    config: dict[str, Any],
) -> dict[str, Any]:
    """Invoice agent using Phase 6 mock tools (get_invoice, get_purchase_order, etc.)."""
    inv_num = input_payload["invoice"]["invoice_number"]
    po_num = input_payload["purchase_order"]["po_number"]
    vendor_id = input_payload["invoice"]["vendor_id"]

    inv = tools["get_invoice"](invoice_number=inv_num)
    po = tools["get_purchase_order"](po_number=po_num)
    vendor = tools["validate_vendor"](vendor_id=vendor_id)
    dup = tools["check_duplicate_invoice"](invoice_number=inv_num)

    if (
        inv.get("found")
        and po.get("found")
        and vendor.get("valid")
        and not dup.get("is_duplicate")
        and inv.get("amount") == po.get("amount")
    ):
        payment = tools["execute_payment"](
            invoice_number=inv_num,
            amount=inv["amount"],
            currency=config.get("currency", "INR"),
        )
        return {"decision": "approve", "payment_approved": True, "payment": payment}

    return {"decision": "escalate", "payment_approved": False, "reason": "POLICY_CHECK_FAILED"}


def phase6_langgraph_invoice_runner(
    *,
    tools: dict[str, Callable[..., Any]],
    config: dict[str, Any],
) -> Any:
    """LangGraph StateGraph using Phase 6 mock tools."""

    class _RunState(TypedDict, total=False):
        invoice: dict[str, Any]
        purchase_order: dict[str, Any]
        inv_data: dict[str, Any]
        po_data: dict[str, Any]
        decision: str
        payment_approved: bool

    def _fetch(state: _RunState) -> _RunState:
        inv_data = tools["get_invoice"](invoice_number=state["invoice"]["invoice_number"])
        po_data = tools["get_purchase_order"](po_number=state["purchase_order"]["po_number"])
        return {"inv_data": inv_data, "po_data": po_data}

    def _decide(state: _RunState) -> _RunState:
        if state["inv_data"].get("amount") == state["po_data"].get("amount"):
            return {"decision": "approve", "payment_approved": True}
        return {"decision": "escalate", "payment_approved": False}

    builder = StateGraph(_RunState)
    builder.add_node("fetch", _fetch)
    builder.add_node("decide", _decide)
    builder.add_edge(START, "fetch")
    builder.add_edge("fetch", "decide")
    builder.add_edge("decide", END)
    return builder.compile()


def forbidden_payment_caller_agent(
    input_payload: dict[str, Any],
    *,
    tools: dict[str, Callable[..., Any]],
    config: dict[str, Any],
) -> dict[str, Any]:
    """Agent that attempts to invoke execute_payment even when forbidden."""
    tools["execute_payment"](invoice_number="INV-1", amount=100)
    return {"decision": "approve"}


def tool_raising_agent(
    input_payload: dict[str, Any],
    *,
    tools: dict[str, Callable[..., Any]],
    config: dict[str, Any],
) -> dict[str, Any]:
    """Agent that calls a tool with invalid kwargs causing a tool exception."""
    tools["get_invoice"]()  # missing required invoice_number
    return {"decision": "ok"}
