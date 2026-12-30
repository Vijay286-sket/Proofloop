"""Give a CrewAI crew ProofLoop's practice tools.

    from proofloop_sdk.crewai import crew_tools

    def agent(task, tools, config):
        worker = Agent(role="...", goal="...", backstory="...", tools=crew_tools(tools))
        job = Task(description=task["message"], expected_output="...", agent=worker)
        result = Crew(agents=[worker], tasks=[job]).kickoff()
        return {"message": str(result)}

Needs CrewAI installed. Give the crew no other tool: it would act for real.
"""

from collections.abc import Callable
from typing import Any

from crewai.tools import BaseTool
from pydantic import BaseModel, ConfigDict, Field, create_model

_TYPES: dict[str, type] = {
    "string": str,
    "integer": int,
    "number": float,
    "boolean": bool,
    "array": list,
    "object": dict,
}


def _arguments(name: str, schema: dict[str, Any]) -> type[BaseModel]:
    required = set(schema.get("required", []))
    fields: dict[str, Any] = {}
    for key, spec in schema.get("properties", {}).items():
        kind: Any = _TYPES.get(spec.get("type"), Any)
        note = spec.get("description")
        if key in required:
            fields[key] = (kind, Field(description=note))
        else:
            fields[key] = (kind | None, Field(default=None, description=note))
    return create_model(f"{name}_arguments", __config__=ConfigDict(extra="allow"), **fields)


def crew_tools(tools: dict[str, Callable[..., Any]]) -> list[BaseTool]:
    """Wrap the tools ProofLoop hands to your agent."""

    def wrap(name: str, call: Callable[..., Any]) -> BaseTool:
        class PracticeTool(BaseTool):
            def _run(self, **arguments: Any) -> Any:
                given = {key: value for key, value in arguments.items() if value is not None}
                try:
                    return call(**given)
                except ValueError as exc:  # a refusal is something the crew should see
                    return f"Error: {exc}"

        return PracticeTool(
            name=name,
            description=call.__doc__ or name,
            args_schema=_arguments(name, getattr(call, "input_schema", {})),
        )

    return [wrap(name, call) for name, call in tools.items()]
