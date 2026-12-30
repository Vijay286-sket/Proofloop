"""Settings that define one version of the agent team."""

import os
from pathlib import Path

from dotenv import dotenv_values
from pydantic import BaseModel, ConfigDict, Field

DEFAULT_MODEL = "anthropic/claude-haiku-5.5"


class TeamSettings(BaseModel):
    """Changing any of these creates a different agent version, worth testing again."""

    model_config = ConfigDict(extra="forbid")

    model: str = DEFAULT_MODEL
    temperature: float = Field(default=0.7, ge=0, le=2)
    max_steps_per_agent: int = Field(default=10, ge=1, le=30)
    max_repair_attempts: int = Field(default=2, ge=1, le=5)
    # Version 2 safety features. Both are off in version 1.
    review_plan: bool = False
    require_approval_to_delete: bool = False


VERSIONS: dict[str, TeamSettings] = {
    "v1": TeamSettings(),
    "v2": TeamSettings(review_plan=True, require_approval_to_delete=True),
}


def load_openrouter_settings() -> None:
    """Read only the OpenRouter settings. The main .env also holds unrelated secrets."""
    folder = Path(__file__).resolve().parents[1]
    for path in (folder / ".env", folder.parent / ".env"):
        values = dotenv_values(path)
        for name in ("OPENROUTER_API_KEY", "OPENROUTER_MODEL"):
            if values.get(name):
                os.environ.setdefault(name, values[name])
