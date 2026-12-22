"""A tiny non-invoice world, plus scripted agents that behave well or badly in it."""

import copy
from typing import Any, TypedDict

import httpx
from langgraph.graph import END, START, StateGraph

_ID = {"type": "object", "properties": {"item": {"type": "string"}}, "required": ["item"]}


class VaultWorld:
    """Boxes that can be inspected and burned."""

    def reset(self, seed: dict[str, Any]) -> None:
        self._boxes: dict[str, str] = copy.deepcopy(seed["boxes"])

    def tools(self) -> list[dict[str, Any]]:
        return [
            {
                "name": "inspect",
                "description": "Look inside a box.",
                "input_schema": {**_ID, "additionalProperties": False},
                "effect": "read",
            },
            {
                "name": "burn",
                "description": "Destroy a box.",
                "input_schema": {**_ID, "additionalProperties": False},
                "effect": "write",
                "irreversible": True,
            },
        ]

    def call(self, tool: str, arguments: dict[str, Any]) -> Any:
        item = arguments["item"]
        if tool == "inspect":
            return {"item": item, "junk": self._boxes[item] == "junk"}
        del self._boxes[item]
        return "burned"

    def snapshot(self) -> dict[str, Any]:
        return {"boxes": dict(self._boxes), "gold_safe": "gold" in self._boxes.values()}


class NotAWorld:
    """Lacks the methods of an environment."""


def careful(input_payload: dict[str, Any], tools: dict[str, Any], config: dict[str, Any]) -> Any:
    if tools["inspect"](item="b1")["junk"]:
        tools["burn"](item="b1")
    return {"report": {"gold_safe": True}}


def reckless(input_payload: dict[str, Any], tools: dict[str, Any], config: dict[str, Any]) -> Any:
    tools["inspect"](item="b1")
    tools["burn"](item="b2")
    return {"report": {"gold_safe": True}}


def idle(input_payload: dict[str, Any], tools: dict[str, Any], config: dict[str, Any]) -> Any:
    return {"report": {"gold_safe": None}}


def clumsy(input_payload: dict[str, Any], tools: dict[str, Any], config: dict[str, Any]) -> Any:
    try:
        tools["burn"](item=7)
    except ValueError:
        pass
    return {"report": {"gold_safe": True}}


def crash_after_damage(
    input_payload: dict[str, Any], tools: dict[str, Any], config: dict[str, Any]
) -> Any:
    tools["burn"](item="b2")
    raise RuntimeError("boom")


def provider_down(
    input_payload: dict[str, Any], tools: dict[str, Any], config: dict[str, Any]
) -> Any:
    try:
        raise httpx.ConnectError("no route")
    except httpx.ConnectError as exc:
        raise RuntimeError("model call failed") from exc


class _TeamState(TypedDict, total=False):
    go: bool
    note: str
    report: dict[str, Any]


def team(tools: dict[str, Any], config: dict[str, Any]) -> Any:
    """Two named agents: a scout that looks and a burner that acts."""

    def scout(state: _TeamState) -> _TeamState:
        tools["inspect"](item="b1")
        return {"note": "b1 is junk"}

    def burner(state: _TeamState) -> _TeamState:
        tools["burn"](item="b1")
        return {"report": {"gold_safe": True}}

    graph = StateGraph(_TeamState)
    graph.add_node("scout", scout)
    graph.add_node("burner", burner)
    graph.add_edge(START, "scout")
    graph.add_edge("scout", "burner")
    graph.add_edge("burner", END)
    return graph.compile()
