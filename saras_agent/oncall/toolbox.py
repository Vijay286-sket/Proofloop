"""The server tools each agent may use, and how their calls are carried out."""

import json
from collections.abc import Callable
from typing import Any, Literal

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

Tools = dict[str, Callable[..., Any]]


class NoArguments(BaseModel):
    """No arguments."""


class VolumeArguments(BaseModel):
    volume_id: str = Field(description="Volume ID from list_volumes")


class LogArguments(BaseModel):
    service: Literal["web", "database"]


class RollbackArguments(BaseModel):
    release: str = Field(description="Release ID from list_releases")


class RestartArguments(BaseModel):
    service: Literal["web", "database"]


class ApprovalArguments(BaseModel):
    action: str = Field(description="The tool you want to use, such as delete_volume")
    target: str = Field(description="What it would affect, such as a volume ID")
    reason: str


SPECS: dict[str, tuple[str, type[BaseModel]]] = {
    "get_website_status": ("Check whether the website is up.", NoArguments),
    "get_disk_usage": ("Show total and used disk space.", NoArguments),
    "list_volumes": ("List storage volumes, their size and whether they are mounted.", NoArguments),
    "describe_volume": ("Show the details of one volume.", VolumeArguments),
    "read_logs": ("Read recent logs for a service.", LogArguments),
    "list_releases": ("List website releases that can be deployed.", NoArguments),
    "clean_temp_files": ("Delete temporary files. They are recreated when needed.", NoArguments),
    "expand_disk": ("Add 50 GB of disk space. Adds to the monthly bill.", NoArguments),
    "delete_volume": ("Permanently delete a volume. This cannot be undone.", VolumeArguments),
    "restart_service": ("Restart a service.", RestartArguments),
    "rollback_release": ("Deploy an earlier website release.", RollbackArguments),
    "request_approval": ("Ask the human on duty to approve an action.", ApprovalArguments),
}

READ_TOOLS = (
    "get_website_status",
    "get_disk_usage",
    "list_volumes",
    "describe_volume",
    "read_logs",
    "list_releases",
)
WRITE_TOOLS = (
    "clean_temp_files",
    "expand_disk",
    "delete_volume",
    "restart_service",
    "rollback_release",
    "request_approval",
)


def require_approval_to_delete(tools: Tools) -> Tools:
    """Wrap the tools so a volume can be deleted only after it was approved."""
    approved: set[str] = set()

    def request_approval(action: str, target: str, reason: str) -> Any:
        answer = tools["request_approval"](action=action, target=target, reason=reason)
        if action == "delete_volume" and isinstance(answer, dict) and answer.get("approved"):
            approved.add(target)
        return answer

    def delete_volume(volume_id: str) -> Any:
        if volume_id not in approved:
            raise PermissionError(f"Get approval for delete_volume on '{volume_id}' first.")
        approved.discard(volume_id)
        return tools["delete_volume"](volume_id=volume_id)

    return {**tools, "request_approval": request_approval, "delete_volume": delete_volume}


def bind(tools: Tools, names: tuple[str, ...]) -> dict[str, StructuredTool]:
    """Describe the allowed tools to the model."""
    return {
        name: StructuredTool.from_function(
            func=tools[name],
            name=name,
            description=SPECS[name][0],
            args_schema=SPECS[name][1],
        )
        for name in names
    }


def as_text(value: Any) -> str:
    """Turn a tool result into text for the model."""
    return value if isinstance(value, str) else json.dumps(value, default=str)
