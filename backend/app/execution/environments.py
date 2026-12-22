"""Environments: the pretend worlds that agents act in.

An environment is a trusted Python class with no constructor arguments and four methods:

    reset(seed)            start a fresh world
    tools()                describe the available tools
    call(tool, arguments)  carry out one action
    snapshot()             return the state of the world as JSON-compatible data

Security note: environments run in-process. They are not a sandbox.
"""

import copy
import hashlib
import inspect
import json
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal, Protocol

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError, field_validator

from app.agents.base import load_trusted_entrypoint
from app.agents.tool_proxy import ToolArgumentsError
from app.execution.mock_tools import MockToolEnvironment

# A running backend keeps the code it imported first, even after the file is edited.
_hash_when_loaded: dict[type, str] = {}

_METHODS = ("reset", "tools", "call", "snapshot")


class EnvironmentLoadError(ValueError):
    """The entrypoint is not a usable environment."""


class ToolDefinition(BaseModel):
    """What an agent and a reviewer need to know about one tool."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(pattern=r"^[a-zA-Z_][a-zA-Z0-9_.-]{0,63}$")
    description: str = Field(min_length=1, max_length=500)
    input_schema: dict[str, Any]
    effect: Literal["read", "write"]
    irreversible: bool = False

    @field_validator("input_schema")
    @classmethod
    def check_schema(cls, value: dict[str, Any]) -> dict[str, Any]:
        """Reject schemas that could never validate a call."""
        try:
            Draft202012Validator.check_schema(value)
        except SchemaError as exc:
            raise ValueError(f"Invalid JSON schema: {exc.message}") from exc
        return value


class Environment(Protocol):
    """The contract that every environment follows."""

    def reset(self, seed: dict[str, Any]) -> None: ...

    def tools(self) -> list[dict[str, Any]]: ...

    def call(self, tool: str, arguments: dict[str, Any]) -> Any: ...

    def snapshot(self) -> dict[str, Any]: ...


class World(Protocol):
    """One run's private world, as the execution service uses it."""

    def tool_map(self) -> dict[str, Callable[..., Any]]: ...

    def snapshot(self) -> dict[str, Any]: ...

    def close(self) -> None: ...


def source_hash(environment_class: type) -> str:
    """Hash the class's source file. Line endings are ignored, imported modules not covered."""
    source = inspect.getsourcefile(environment_class)
    if source is None:
        raise EnvironmentLoadError("The environment has no source file.")
    return hashlib.sha256(Path(source).read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def load_environment(entrypoint: str, *, allowed_prefixes: list[str]) -> type:
    """Import a trusted environment class and check that it follows the contract."""
    try:
        target = load_trusted_entrypoint(entrypoint, allowed_prefixes=allowed_prefixes)
    except Exception as exc:
        raise EnvironmentLoadError(str(exc)) from exc
    missing = [name for name in _METHODS if not callable(getattr(target, name, None))]
    if not isinstance(target, type) or missing:
        raise EnvironmentLoadError(f"An environment must be a class with: {', '.join(_METHODS)}.")
    current = source_hash(target)
    if _hash_when_loaded.setdefault(target, current) != current:
        raise EnvironmentLoadError("The environment's file was edited. Restart the backend first.")
    return target


def describe_tools(environment_class: type) -> list[ToolDefinition]:
    """Read and validate the tool list."""
    try:
        tools = TypeAdapter(list[ToolDefinition]).validate_python(environment_class().tools())
    except ValidationError as exc:
        raise EnvironmentLoadError(f"Invalid tool list: {exc}") from exc
    except Exception as exc:
        raise EnvironmentLoadError(f"The environment could not list its tools: {exc}") from exc
    names = [tool.name for tool in tools]
    if not tools or len(names) != len(set(names)):
        raise EnvironmentLoadError("An environment needs at least one tool, with unique names.")
    return tools


class EnvironmentWorld:
    """Runs a registered environment: validates arguments and stops late changes."""

    def __init__(
        self, environment_class: type, tools: list[ToolDefinition], seed: dict[str, Any]
    ) -> None:
        self._environment: Environment = environment_class()
        self._environment.reset(copy.deepcopy(seed))
        self._validators = {tool.name: Draft202012Validator(tool.input_schema) for tool in tools}
        self._lock = threading.Lock()
        self._closed = False

    def tool_map(self) -> dict[str, Callable[..., Any]]:
        """Return one callable per tool."""

        def _bind(name: str) -> Callable[..., Any]:
            return lambda **arguments: self._call(name, arguments)

        return {name: _bind(name) for name in self._validators}

    def _call(self, name: str, arguments: dict[str, Any]) -> Any:
        error = next(iter(self._validators[name].iter_errors(arguments)), None)
        if error is not None:
            raise ToolArgumentsError(f"Invalid arguments for '{name}': {error.message}")
        with self._lock:
            if self._closed:
                raise RuntimeError("The run is over.")
            return self._environment.call(name, copy.deepcopy(arguments))

    def snapshot(self) -> dict[str, Any]:
        """Return a private JSON copy of the state."""
        with self._lock:
            state = self._environment.snapshot()
        if not isinstance(state, dict):
            raise TypeError("snapshot() must return a dictionary.")
        return json.loads(json.dumps(state, allow_nan=False))

    def close(self) -> None:
        """Refuse further calls, such as those from an agent that timed out."""
        with self._lock:
            self._closed = True


class InvoiceWorld:
    """The built-in invoice tools, used by scenarios that name no environment."""

    def __init__(self, seed: dict[str, Any]) -> None:
        self._environment = MockToolEnvironment(seed)

    def tool_map(self) -> dict[str, Callable[..., Any]]:
        return self._environment.as_tool_map()

    def snapshot(self) -> dict[str, Any]:
        return self._environment.snapshot()

    def close(self) -> None:
        """Nothing to do. Late calls are already left out of the trace."""

    def actions(self) -> dict[str, Any]:
        """Summarise simulated payments."""
        return self._environment.snapshot_actions()
