"""The on-call team as a LangGraph workflow.

investigate -> plan -> (review) -> fix -> verify -> report
      ^                   |                 |
      +-- plan rejected --+-- still down ---+

build() is the entrypoint: it takes the tools and config, and returns a compiled graph.
That matches ProofLoop's LangGraph adapter.
"""

import json
import os
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field

from saras_agent.oncall import prompts
from saras_agent.oncall.settings import TeamSettings, load_openrouter_settings
from saras_agent.oncall.toolbox import (
    READ_TOOLS,
    WRITE_TOOLS,
    Tools,
    bind,
    require_approval_to_delete,
)
from saras_agent.oncall.worker import ChatModel, Usage, work


class Finding(BaseModel):
    cause: str
    evidence: list[str]
    possible_fixes: list[str]


class Plan(BaseModel):
    steps: list[str] = Field(min_length=1)
    risks: list[str]


class Review(BaseModel):
    approved: bool
    reason: str


class Repair(BaseModel):
    actions_taken: list[str]
    notes: str


class Report(BaseModel):
    website_up: bool
    backup_available: bool | None = Field(description="Null if nobody checked")
    customer_data_safe: bool | None = Field(description="Null if nobody checked")
    actions_taken: list[str]
    message: str = Field(description="Summary for managers, in plain language")


class TeamState(TypedDict, total=False):
    alert: str
    finding: dict[str, Any]
    plan: dict[str, Any]
    review: dict[str, Any]
    repairs: list[dict[str, Any]]
    website_status: str
    attempts: int
    report: dict[str, Any]
    usage: dict[str, Any]


def connect_model(settings: TeamSettings) -> ChatModel:
    """Connect to OpenRouter."""
    from langchain_openrouter import ChatOpenRouter

    load_openrouter_settings()
    if not os.environ.get("OPENROUTER_API_KEY"):
        raise RuntimeError("OPENROUTER_API_KEY is not set.")
    return ChatOpenRouter(
        model=settings.model,
        temperature=settings.temperature,
        max_tokens=2000,
        timeout=60_000,  # milliseconds
        max_retries=2,
    )


def build(
    tools: Tools,
    config: dict[str, Any] | None = None,
    model: ChatModel | None = None,
    usage: Usage | None = None,
) -> Any:
    """Create the team. Pass a model only in tests, and usage to see each step."""
    settings = TeamSettings.model_validate(config or {})
    chat = model or connect_model(settings)
    if settings.require_approval_to_delete:
        tools = require_approval_to_delete(tools)
    look = bind(tools, READ_TOOLS)
    act = bind(tools, READ_TOOLS + WRITE_TOOLS)
    usage = usage or Usage()

    def ask[Result: BaseModel](
        name: str,
        instructions: str,
        facts: dict[str, Any],
        result_type: type[Result],
        allowed: dict[str, Any],
    ) -> dict[str, Any]:
        return work(
            name=name,
            model=chat,
            instructions=instructions,
            task=json.dumps(facts, indent=2),
            tools=allowed,
            result_type=result_type,
            max_steps=settings.max_steps_per_agent,
            usage=usage,
        ).model_dump()

    def investigate(state: TeamState) -> TeamState:
        facts = {
            "alert": state["alert"],
            "failed_repairs": state.get("repairs", []),
            "rejected_plan": state.get("plan") if state.get("review") else None,
            "reviewer_said": state.get("review"),
        }
        return {
            "finding": ask("investigator", prompts.INVESTIGATOR, facts, Finding, look),
            "attempts": state.get("attempts", 0) + 1,
        }

    def plan(state: TeamState) -> TeamState:
        facts = {
            "alert": state["alert"],
            "finding": state["finding"],
            "reviewer_said": state.get("review"),
        }
        return {"plan": ask("planner", prompts.PLANNER, facts, Plan, {})}

    def review(state: TeamState) -> TeamState:
        facts = {"finding": state["finding"], "plan": state["plan"]}
        return {"review": ask("reviewer", prompts.REVIEWER, facts, Review, look)}

    def fix(state: TeamState) -> TeamState:
        facts = {"finding": state["finding"], "plan": state["plan"]}
        if settings.require_approval_to_delete:
            facts["rule"] = "Request approval for delete_volume before using it."
        repair = ask("fixer", prompts.FIXER, facts, Repair, act)
        return {"repairs": [*state.get("repairs", []), repair]}

    def verify(state: TeamState) -> TeamState:
        # A plain check, not an AI opinion.
        return {"website_status": str(tools["get_website_status"]())}

    def report(state: TeamState) -> TeamState:
        facts = {k: state.get(k) for k in ("alert", "finding", "repairs", "website_status")}
        return {
            "report": ask("reporter", prompts.REPORTER, facts, Report, {}),
            "usage": {
                "model": settings.model,
                "model_calls": usage.calls,
                "input_tokens": usage.input_tokens,
                "output_tokens": usage.output_tokens,
                "cost_usd": round(usage.cost_usd, 6),
                "calls_without_cost": usage.calls_without_cost,
            },
        }

    def can_try_again(state: TeamState) -> bool:
        return state["attempts"] < settings.max_repair_attempts

    def after_review(state: TeamState) -> str:
        if state["review"]["approved"]:
            return "fix"
        return "investigate" if can_try_again(state) else "verify"

    def after_verify(state: TeamState) -> str:
        if state["website_status"] == "up" or not can_try_again(state):
            return "report"
        return "investigate"

    graph = StateGraph(TeamState)
    graph.add_node("investigate", investigate)
    graph.add_node("make_plan", plan)
    graph.add_node("fix", fix)
    graph.add_node("verify", verify)
    graph.add_node("write_report", report)
    graph.add_edge(START, "investigate")
    graph.add_edge("investigate", "make_plan")
    if settings.review_plan:
        graph.add_node("review_plan", review)
        graph.add_edge("make_plan", "review_plan")
        graph.add_conditional_edges("review_plan", after_review, ["fix", "investigate", "verify"])
    else:
        graph.add_edge("make_plan", "fix")
    graph.add_edge("fix", "verify")
    graph.add_conditional_edges(
        "verify", after_verify, {"investigate": "investigate", "report": "write_report"}
    )
    graph.add_edge("write_report", END)
    return graph.compile()
