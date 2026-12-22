"""LangGraph agent adapter (LangGraph-specific imports isolated here)."""

from typing import Any

from langgraph.config import get_config
from langgraph.graph.state import CompiledStateGraph

from app.agents.base import BaseAgentAdapter
from app.agents.contracts import AgentExecutionContext, AgentExecutionInput
from app.agents.events import EventCollector
from app.agents.redaction import redact_sensitive_data
from app.agents.tool_proxy import ToolProxy


class LangGraphAdapter(BaseAgentAdapter):
    """Executes a trusted LangGraph CompiledStateGraph or graph factory."""

    adapter_type = "langgraph"
    unsupported_fields = ["hidden_chain_of_thought", "raw_provider_token_logprobs"]

    def current_actor(self) -> str | None:
        """Each graph node is treated as one agent."""
        try:
            return get_config().get("metadata", {}).get("langgraph_node")
        except RuntimeError:  # called outside a graph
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
        safe_config = redact_sensitive_data(context.config_snapshot)

        if isinstance(target, CompiledStateGraph):
            graph = target
        elif callable(target):
            graph = target(tools=proxy.as_callable_map(), config=safe_config)
        else:
            raise TypeError(
                "LangGraph entrypoint must be a CompiledStateGraph or a factory returning one."
            )

        if not hasattr(graph, "stream") and not hasattr(graph, "invoke"):
            raise TypeError("LangGraph factory did not return a valid compiled graph.")

        initial_state = dict(agent_input.input_payload)
        final_state: dict[str, Any] = dict(initial_state)

        if hasattr(graph, "stream"):
            for update in graph.stream(initial_state, stream_mode="updates"):
                if isinstance(update, dict):
                    for node_name, node_payload in update.items():
                        collector.record(
                            "graph_node_completed",
                            {"node": str(node_name), "update": node_payload},
                            actor=str(node_name),
                        )
                        if isinstance(node_payload, dict):
                            final_state.update(node_payload)
            return final_state

        return graph.invoke(initial_state)
