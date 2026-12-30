"""Adapter for an agent that calls ProofLoop from its own machine.

The run waits in a thread of its own for the agent's next request. Tool calls, timeouts and the
trace are therefore handled exactly as for an agent that runs here.
"""

import queue
from concurrent.futures import Future
from dataclasses import dataclass, field
from typing import Any

from app.agents.base import BaseAgentAdapter
from app.agents.contracts import AgentExecutionContext, AgentExecutionInput
from app.agents.events import EventCollector
from app.agents.tool_proxy import ToolAccessError, ToolArgumentsError, ToolProxy


class LinkedAgentError(RuntimeError):
    """The agent's machine reported that the agent failed."""


@dataclass
class ToolRequest:
    tool: str
    arguments: dict[str, Any]
    answer: Future = field(default_factory=Future)


@dataclass
class Finished:
    output: dict[str, Any] | None = None
    error: str | None = None


class LinkedAgentAdapter(BaseAgentAdapter):
    """Carry out what the agent's machine asks for until it says that it is done."""

    adapter_type = "sdk"
    unsupported_fields = ["hidden_chain_of_thought", "model_token_logprobs", "agent_source_code"]

    def __init__(self) -> None:
        super().__init__(allowed_entrypoint_prefixes=[])
        self.inbox: queue.Queue[ToolRequest | Finished] = queue.Queue()
        self._acted = False

    def is_outage(self, exc: BaseException) -> bool:
        return False

    def _load_target(self, context: AgentExecutionContext) -> Any:
        return None

    def _run_framework(
        self,
        *,
        target: Any,
        agent_input: AgentExecutionInput,
        context: AgentExecutionContext,
        proxy: ToolProxy,
        collector: EventCollector,
    ) -> Any:
        while True:
            # The soft timeout in execute() gives up on this thread. This ends it later.
            message = self.inbox.get(timeout=context.timeout_seconds + 1)
            if isinstance(message, Finished):
                if message.error is not None:
                    raise LinkedAgentError(message.error)
                return message.output
            try:
                result = proxy.call(message.tool, **message.arguments)
                message.answer.set_result({"ok": True, "result": result})
            except (ToolAccessError, ToolArgumentsError) as exc:
                message.answer.set_result({"ok": False, "error": str(exc)})
            except Exception as exc:  # noqa: BLE001 - the agent is told, as a local agent would be
                error = f"The tool failed: {type(exc).__name__}"
                message.answer.set_result({"ok": False, "error": error})
