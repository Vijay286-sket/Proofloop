"""One agent at work: think, use a tool, look at the result, repeat until finished."""

from dataclasses import dataclass, field
from typing import Any, Protocol

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import StructuredTool
from pydantic import BaseModel, ValidationError

from saras_agent.oncall.toolbox import as_text


class ChatModel(Protocol):
    """The parts of a LangChain chat model that the team needs."""

    def bind_tools(self, tools: list[Any]) -> Any: ...


class AgentDidNotFinishError(RuntimeError):
    """The agent used all its steps without finishing."""


@dataclass
class Usage:
    """What the models consumed. Cost is only counted when the provider reports it."""

    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    calls_without_cost: int = 0
    steps: list[dict[str, Any]] = field(default_factory=list)

    def add(self, message: AIMessage) -> None:
        self.calls += 1
        tokens = message.usage_metadata or {}
        self.input_tokens += tokens.get("input_tokens", 0)
        self.output_tokens += tokens.get("output_tokens", 0)
        cost = message.response_metadata.get("cost")
        if cost is None:
            self.calls_without_cost += 1
        else:
            self.cost_usd += float(cost)


def work[Result: BaseModel](
    *,
    name: str,
    model: ChatModel,
    instructions: str,
    task: str,
    tools: dict[str, StructuredTool],
    result_type: type[Result],
    max_steps: int,
    usage: Usage,
) -> Result:
    """Run one agent until it calls 'finish' with a valid result."""

    def finish(**_: Any) -> None:
        """Only described to the model. The loop handles the call."""

    finish_tool = StructuredTool.from_function(
        func=finish,
        name="finish",
        description="Call this once, when you are done, with your result.",
        args_schema=result_type,
    )
    bound = model.bind_tools([*tools.values(), finish_tool])
    messages: list[Any] = [SystemMessage(instructions), HumanMessage(task)]

    for _ in range(max_steps):
        reply: AIMessage = bound.invoke(messages)
        usage.add(reply)
        messages.append(reply)

        for call in reply.invalid_tool_calls:
            messages.append(
                ToolMessage("Error: the arguments were not valid JSON.", tool_call_id=call["id"])
            )
        if not reply.tool_calls and not reply.invalid_tool_calls:
            messages.append(HumanMessage("Use a tool, or call 'finish' if you are done."))
            continue

        result: Result | None = None
        for call in reply.tool_calls:
            if call["name"] == "finish":
                if len(reply.tool_calls) > 1:
                    answer = "Error: call 'finish' on its own, after seeing the other results."
                else:
                    try:
                        result = result_type.model_validate(call["args"])
                        answer = "Done."
                    except ValidationError as exc:
                        answer = f"Error: {exc}"
            elif call["name"] not in tools:
                answer = f"Error: you do not have a tool called '{call['name']}'."
            else:
                try:
                    answer = as_text(tools[call["name"]].invoke(call["args"]))
                except Exception as exc:  # noqa: BLE001 - the agent must see why it failed
                    answer = f"Error: {exc}"
            usage.steps.append(
                {"agent": name, "tool": call["name"], "arguments": call["args"], "result": answer}
            )
            messages.append(ToolMessage(answer, tool_call_id=call["id"]))
        if result is not None:
            return result

    raise AgentDidNotFinishError(f"{name} did not finish within {max_steps} steps.")
