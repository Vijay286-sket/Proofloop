"""Custom Python agent adapter."""

from typing import Any

from app.agents.base import BaseAgentAdapter
from app.agents.contracts import AgentExecutionContext, AgentExecutionInput
from app.agents.events import EventCollector
from app.agents.redaction import redact_sensitive_data
from app.agents.tool_proxy import ToolProxy


class CustomPythonAdapter(BaseAgentAdapter):
    """Executes a trusted Python callable with injected ToolProxy callables."""

    adapter_type = "custom_python"
    unsupported_fields = ["hidden_chain_of_thought", "model_token_logprobs"]

    def _run_framework(
        self,
        *,
        target: Any,
        agent_input: AgentExecutionInput,
        context: AgentExecutionContext,
        proxy: ToolProxy,
        collector: EventCollector,
    ) -> Any:
        if not callable(target):
            raise TypeError("Custom Python entrypoint must be callable.")

        safe_config = redact_sensitive_data(context.config_snapshot)
        return target(
            agent_input.input_payload,
            tools=proxy.as_callable_map(),
            config=safe_config,
        )
