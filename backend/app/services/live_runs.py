"""Runs that are waiting for an agent on another machine.

Their practice worlds live in this process. A restart loses them, and their trials then count
as invalid. Running several API processes would need a shared store instead.
"""

import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeoutError
from dataclasses import dataclass
from typing import Any

from app.agents.contracts import (
    AgentExecutionContext,
    AgentExecutionInput,
    AgentExecutionResult,
)
from app.agents.linked_agent import Finished, LinkedAgentAdapter, ToolRequest
from app.execution.environments import World


@dataclass
class LiveRun:
    adapter: LinkedAgentAdapter
    world: World
    allowed_tools: tuple[str, ...]
    result: "Future[AgentExecutionResult]"

    def call(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any] | None:
        """Carry out one tool call. None means that the run is over."""
        if self.result.done():
            return None
        request = ToolRequest(tool, arguments)
        self.adapter.inbox.put(request)
        while True:
            try:
                return request.answer.result(timeout=0.1)
            except FuturesTimeoutError:
                if self.result.done():
                    return None

    def finish(self, *, output: dict[str, Any] | None, error: str | None) -> AgentExecutionResult:
        """End the run and return everything that was observed."""
        self.adapter.inbox.put(Finished(output=output, error=error))
        result = self.result.result()
        self.world.close()
        return result


_RUNS: dict[uuid.UUID, LiveRun] = {}


def open_run(
    run_id: uuid.UUID,
    *,
    agent_input: AgentExecutionInput,
    context: AgentExecutionContext,
    world: World,
) -> None:
    """Start waiting for the agent."""
    adapter = LinkedAgentAdapter()
    pool = ThreadPoolExecutor(max_workers=1)
    result = pool.submit(adapter.execute, agent_input, context)
    pool.shutdown(wait=False)
    _RUNS[run_id] = LiveRun(adapter, world, context.allowed_tools, result)


def get(run_id: uuid.UUID) -> LiveRun | None:
    return _RUNS.get(run_id)


def forget(run_id: uuid.UUID) -> None:
    _RUNS.pop(run_id, None)


def close_all() -> None:
    """Drop every open run, ending its thread."""
    for run_id, run in list(_RUNS.items()):
        run.finish(output=None, error="ProofLoop stopped.")
        forget(run_id)
