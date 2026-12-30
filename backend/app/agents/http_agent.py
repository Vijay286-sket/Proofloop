"""Adapter for an agent that runs elsewhere and answers over HTTP, one turn at a time.

ProofLoop sends the task, the tools and what has happened so far. The agent answers with the
tool calls it wants, or with its final output. ProofLoop carries the calls out itself, so the
agent never needs an address to call back.
"""

import hashlib
import hmac
import json
import time
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from app.agents import outbound
from app.agents.base import BaseAgentAdapter
from app.agents.contracts import AgentExecutionContext, AgentExecutionInput
from app.agents.events import EventCollector
from app.agents.redaction import redact_sensitive_data
from app.agents.tool_proxy import ToolAccessError, ToolArgumentsError, ToolProxy

PROTOCOL = "proofloop/1"
MAX_CALLS_PER_TURN = 10


class AgentProtocolError(ValueError):
    """The agent's answer does not follow the protocol."""


class _ToolCall(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tool: str = Field(min_length=1, max_length=64)
    arguments: dict[str, Any] = Field(default_factory=dict)


class _Turn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tool_calls: list[_ToolCall] = Field(default_factory=list, max_length=MAX_CALLS_PER_TURN)
    output: dict[str, Any] | None = None
    actor: str | None = Field(default=None, max_length=100)

    @model_validator(mode="after")
    def one_or_the_other(self) -> "_Turn":
        if bool(self.tool_calls) == (self.output is not None):
            raise ValueError("Send either 'tool_calls' or 'output'.")
        return self


def sign(key: str, timestamp: str, body: bytes) -> str:
    """Sign a request, so that the agent can check that it came from ProofLoop."""
    return hmac.new(key.encode(), f"{timestamp}.".encode() + body, hashlib.sha256).hexdigest()


class HttpAgentAdapter(BaseAgentAdapter):
    """Run a remote agent against the local practice world."""

    adapter_type = "http"
    unsupported_fields = ["hidden_chain_of_thought", "model_token_logprobs", "agent_source_code"]

    def __init__(self, *, max_turns: int, allowed_hosts: list[str]) -> None:
        super().__init__(allowed_entrypoint_prefixes=[])
        self._max_turns = max_turns
        self._allowed_hosts = allowed_hosts
        self._actor: str | None = None
        self._acted = False

    def current_actor(self) -> str | None:
        return self._actor

    def is_outage(self, exc: BaseException) -> bool:
        # The agent chooses what to answer. Once it has done something, a failure counts.
        return not self._acted and super().is_outage(exc)

    def _load_target(self, context: AgentExecutionContext) -> Any:
        return outbound.check_url(context.entrypoint, allowed_hosts=self._allowed_hosts)

    def _run_framework(
        self,
        *,
        target: Any,
        agent_input: AgentExecutionInput,
        context: AgentExecutionContext,
        proxy: ToolProxy,
        collector: EventCollector,
    ) -> Any:
        history: list[dict[str, Any]] = []
        deadline = time.monotonic() + context.timeout_seconds
        for turn_number in range(1, self._max_turns + 1):
            turn = self._ask(
                target,
                context,
                {
                    "protocol": PROTOCOL,
                    "run_id": str(context.run_id),
                    "turn": turn_number,
                    "input": agent_input.input_payload,
                    "business_context": agent_input.business_context,
                    "config": redact_sensitive_data(context.config_snapshot),
                    "tools": context.tool_definitions,
                    "history": history,
                },
                timeout=max(deadline - time.monotonic(), 0.1),
            )
            self._actor = turn.actor
            if turn.output is not None:
                return turn.output
            for call in turn.tool_calls:
                history.append(self._carry_out(proxy, call))
        raise AgentProtocolError(f"No final output after {self._max_turns} turns.")

    def _ask(
        self,
        target: outbound.Target,
        context: AgentExecutionContext,
        request: dict[str, Any],
        *,
        timeout: float,
    ) -> _Turn:
        body = json.dumps(request).encode()
        timestamp = str(int(time.time()))
        answer = outbound.post(
            target,
            body=body,
            headers={
                "Content-Type": "application/json",
                "X-ProofLoop-Timestamp": timestamp,
                "X-ProofLoop-Signature": f"sha256={sign(context.signing_key, timestamp, body)}",
            },
            timeout=timeout,
        )
        try:
            return _Turn.model_validate_json(answer)
        except ValidationError as exc:
            reason = exc.errors()[0]["msg"]
            raise AgentProtocolError(f"The agent's answer is not valid: {reason}") from exc

    def _carry_out(self, proxy: ToolProxy, call: _ToolCall) -> dict[str, Any]:
        done: dict[str, Any] = {"tool": call.tool, "arguments": call.arguments}
        self._acted = True
        try:
            done.update(ok=True, result=proxy.call(call.tool, **call.arguments))
        except (ToolAccessError, ToolArgumentsError) as exc:
            done.update(ok=False, error=str(exc))
        except Exception as exc:  # noqa: BLE001 - the agent is told, as a local agent would be
            done.update(ok=False, error=f"The tool failed: {type(exc).__name__}")
        return done
