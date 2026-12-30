"""What an agent on another machine and ProofLoop say to each other."""

import uuid
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ClaimRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agent_version_id: uuid.UUID


class ClaimedRun(BaseModel):
    """One trial to carry out."""

    run_id: uuid.UUID
    input: dict[str, Any]
    business_context: dict[str, Any]
    config: dict[str, Any]
    tools: list[dict[str, Any]]
    timeout_seconds: float


class ClaimResponse(BaseModel):
    run: ClaimedRun | None


class ToolCallRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    arguments: dict[str, Any] = Field(default_factory=dict)


class CompleteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    output: dict[str, Any] | None = None
    error: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def one_or_the_other(self) -> "CompleteRequest":
        if (self.output is None) == (self.error is None):
            raise ValueError("Send either 'output' or 'error'.")
        return self
