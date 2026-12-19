"""Adapter factory/registry mapping adapter_type to concrete adapter instances."""

from fastapi import status

from app.agents.base import BaseAgentAdapter
from app.agents.custom_python import CustomPythonAdapter
from app.agents.langgraph_adapter import LangGraphAdapter
from app.core.config import Settings
from app.core.exceptions import AppError

SUPPORTED_ADAPTER_TYPES: frozenset[str] = frozenset({"custom_python", "langgraph"})


def get_adapter(adapter_type: str, *, settings: Settings) -> BaseAgentAdapter:
    """Instantiate the adapter for a supported framework, rejecting unsupported ones."""
    prefixes = settings.allowed_agent_entrypoint_prefixes
    if adapter_type == "custom_python":
        return CustomPythonAdapter(allowed_entrypoint_prefixes=prefixes)
    if adapter_type == "langgraph":
        return LangGraphAdapter(allowed_entrypoint_prefixes=prefixes)

    raise AppError(
        code="UNSUPPORTED_ADAPTER_TYPE",
        message=f"Adapter type '{adapter_type}' is not supported in this release.",
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
    )
