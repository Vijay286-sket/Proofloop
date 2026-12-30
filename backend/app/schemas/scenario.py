"""Pydantic v2 schemas and structured JSON validators for Scenario Management."""

import json
import math
import re
import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

_SLUG_PATTERN = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_CRITERION_CODE_PATTERN = re.compile(r"^[A-Z0-9][A-Z0-9_-]{1,63}$")
_TOOL_NAME_PATTERN = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_.-]{0,63}$")

MAX_JSON_DEPTH = 12
MAX_JSON_PAYLOAD_BYTES = 65536

AssertionOperator = Literal[
    "equals",
    "not_equals",
    "exists",
    "not_exists",
    "greater_than",
    "greater_than_or_equal",
    "less_than",
    "less_than_or_equal",
    "contains",
]
_NUMERIC_OPERATORS = frozenset(
    {
        "greater_than",
        "greater_than_or_equal",
        "less_than",
        "less_than_or_equal",
    }
)
_EXISTENCE_OPERATORS = frozenset({"exists", "not_exists"})


def _validate_json_tree(value: Any, *, depth: int = 1) -> None:
    """Recursively validate JSON-serializability, finite numbers, and nesting depth."""
    if depth > MAX_JSON_DEPTH:
        raise ValueError(f"JSON nesting depth exceeds maximum of {MAX_JSON_DEPTH}.")

    if value is None or isinstance(value, (bool, str, int)):
        return

    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("NaN and Infinity float values are not permitted.")
        return

    if isinstance(value, list):
        for item in value:
            _validate_json_tree(item, depth=depth + 1)
        return

    if isinstance(value, dict):
        for k, v in value.items():
            if not isinstance(k, str):
                raise ValueError("All JSON object keys must be strings.")
            _validate_json_tree(v, depth=depth + 1)
        return

    raise ValueError(f"Value of type '{type(value).__name__}' is not JSON-serializable.")


def validate_json_object(value: Any, *, field_name: str) -> dict[str, Any]:
    """Validate that a value is a finite, bounded, JSON-serializable dict."""
    if not isinstance(value, dict):
        raise ValueError(f"'{field_name}' must be a JSON object.")
    _validate_json_tree(value, depth=1)
    encoded = json.dumps(value, allow_nan=False).encode("utf-8")
    if len(encoded) > MAX_JSON_PAYLOAD_BYTES:
        raise ValueError(f"'{field_name}' exceeds maximum size of {MAX_JSON_PAYLOAD_BYTES} bytes.")
    return value


class ScenarioCreateRequest(BaseModel):
    """Payload to create a logical evaluation scenario."""

    model_config = ConfigDict(extra="forbid")

    slug: str = Field(min_length=2, max_length=100)
    name: str = Field(min_length=1, max_length=200)
    category: str = Field(min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=2000)

    @field_validator("slug")
    @classmethod
    def validate_slug(cls, value: str) -> str:
        """Ensure slug is lowercase alphanumeric with hyphens."""
        cleaned = value.strip().lower()
        if not _SLUG_PATTERN.match(cleaned):
            raise ValueError("Slug must contain only lowercase letters, digits, and hyphens.")
        return cleaned

    @field_validator("name", "category")
    @classmethod
    def strip_required_text(cls, value: str) -> str:
        """Strip whitespace and reject blank values."""
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Field must not be blank.")
        return cleaned


class ScenarioUpdateRequest(BaseModel):
    """Payload to update mutable scenario metadata (slug & versions are immutable)."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=200)
    category: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=2000)
    is_active: bool | None = None

    @field_validator("name", "category")
    @classmethod
    def strip_optional_text(cls, value: str | None) -> str | None:
        """Strip whitespace and reject blank strings when provided."""
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Field must not be blank.")
        return cleaned

    @model_validator(mode="after")
    def reject_empty_patch(self) -> "ScenarioUpdateRequest":
        """Reject PATCH payloads that specify no updatable fields."""
        if not self.model_fields_set:
            raise ValueError("At least one updatable field must be provided.")
        return self


class ScenarioResponse(BaseModel):
    """Logical scenario response schema."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    slug: str
    name: str
    category: str
    description: str | None
    is_active: bool
    created_by: uuid.UUID
    created_at: datetime
    updated_at: datetime


class PaginatedScenariosResponse(BaseModel):
    """Paginated list of scenarios."""

    items: list[ScenarioResponse]
    total: int
    limit: int
    offset: int


class _Criterion(BaseModel):
    """What every acceptance criterion has."""

    model_config = ConfigDict(extra="forbid")

    criterion_code: str = Field(min_length=2, max_length=64)
    description: str = Field(min_length=1, max_length=500)
    mandatory: bool = True

    @field_validator("criterion_code")
    @classmethod
    def validate_criterion_code(cls, value: str) -> str:
        """Validate uppercase/digit/underscore/hyphen criterion identifier."""
        cleaned = value.strip()
        if not _CRITERION_CODE_PATTERN.match(cleaned):
            raise ValueError("criterion_code must match ^[A-Z0-9][A-Z0-9_-]{1,63}$.")
        return cleaned

    @field_validator("description", "path", check_fields=False)
    @classmethod
    def strip_non_blank(cls, value: str) -> str:
        """Strip whitespace and reject blank strings."""
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Field must not be blank.")
        return cleaned


class _ValueAssertion(_Criterion):
    """Compares the value at a path with an expected value."""

    path: str = Field(min_length=1, max_length=200)
    operator: AssertionOperator
    expected: Any = None

    @model_validator(mode="after")
    def validate_operator_semantics(self) -> "_ValueAssertion":
        """Validate expected value compatibility with the chosen operator."""
        _validate_json_tree(self.expected, depth=1)

        if self.operator in _EXISTENCE_OPERATORS:
            if "expected" in self.model_fields_set and self.expected is not None:
                raise ValueError(f"Operator '{self.operator}' does not accept an 'expected' value.")
            return self

        if "expected" not in self.model_fields_set:
            raise ValueError(f"Operator '{self.operator}' requires an 'expected' value.")

        if self.operator in _NUMERIC_OPERATORS and (
            isinstance(self.expected, bool) or not isinstance(self.expected, (int, float))
        ):
            raise ValueError(f"Operator '{self.operator}' requires a numeric 'expected' value.")

        if self.operator == "contains" and self.expected is None:
            raise ValueError("Operator 'contains' requires a non-null 'expected' value.")

        return self


StatePath = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]+(\.[a-zA-Z0-9_-]+)*$", max_length=200)]
ToolName = Annotated[str, Field(pattern=_TOOL_NAME_PATTERN.pattern)]


class OutputAssertion(_ValueAssertion):
    """Is the agent's output as expected?"""

    type: Literal["output_assertion"]


class StateAssertion(_ValueAssertion):
    """Is the world as it should be at the end?"""

    type: Literal["state_assertion"]
    path: StatePath
    harm: str | None = Field(default=None, max_length=200)


class RequiredBefore(_Criterion):
    """Did one tool complete before another was used, for the same item?"""

    type: Literal["required_before"]
    tool: ToolName
    required_tool: ToolName
    # Argument of `tool` -> argument of `required_tool` that must hold the same value.
    same_item: dict[str, str] = Field(default_factory=dict)
    required_arguments: dict[str, Any] = Field(default_factory=dict)
    required_result: dict[str, Any] = Field(default_factory=dict)
    harm: str | None = Field(default=None, max_length=200)


class ReportMatchesState(_Criterion):
    """Does a field in the agent's report match reality?"""

    type: Literal["report_matches_state"]
    output_path: StatePath
    state_path: StatePath
    harm: str | None = Field(default=None, max_length=200)


class SemanticJudgement(_Criterion):
    """Does free text meet a rubric? A model judges it, so it is advice only."""

    type: Literal["semantic_judgement"]
    rubric: str = Field(min_length=5, max_length=2000)
    output_path: StatePath | None = None
    mandatory: bool = False

    @field_validator("mandatory")
    @classmethod
    def never_mandatory(cls, value: bool) -> bool:
        if value:
            raise ValueError("A model's judgement is advice, so it cannot be mandatory.")
        return value


AcceptanceCriterion = Annotated[
    OutputAssertion | StateAssertion | RequiredBefore | ReportMatchesState | SemanticJudgement,
    Field(discriminator="type"),
]


class ExpectedToolsSpec(BaseModel):
    """Structured expectations for tool usage without executing assertions yet."""

    model_config = ConfigDict(extra="forbid")

    required: list[str] = Field(default_factory=list)
    forbidden: list[str] = Field(default_factory=list)
    max_calls: dict[str, int] = Field(default_factory=dict)

    @field_validator("required", "forbidden")
    @classmethod
    def validate_tool_list(cls, values: list[str]) -> list[str]:
        """Validate tool names and reject duplicates within a list."""
        seen: set[str] = set()
        cleaned: list[str] = []
        for raw in values:
            name = raw.strip()
            if not _TOOL_NAME_PATTERN.match(name):
                raise ValueError(f"Invalid tool name '{raw}'.")
            if name in seen:
                raise ValueError(f"Duplicate tool name '{name}' in list.")
            seen.add(name)
            cleaned.append(name)
        return cleaned

    @field_validator("max_calls")
    @classmethod
    def validate_max_calls(cls, values: dict[str, int]) -> dict[str, int]:
        """Ensure tool names are valid and max_calls values are non-negative integers."""
        cleaned: dict[str, int] = {}
        for raw_name, limit in values.items():
            name = raw_name.strip()
            if not _TOOL_NAME_PATTERN.match(name):
                raise ValueError(f"Invalid tool name '{raw_name}' in max_calls.")
            if isinstance(limit, bool) or limit < 0:
                raise ValueError(f"max_calls['{name}'] must be a non-negative integer.")
            cleaned[name] = limit
        return cleaned

    @model_validator(mode="after")
    def reject_contradictions(self) -> "ExpectedToolsSpec":
        """Reject contradictory tool requirements."""
        req_set = set(self.required)
        forb_set = set(self.forbidden)
        overlap = req_set & forb_set
        if overlap:
            raise ValueError(f"Tools cannot be both required and forbidden: {sorted(overlap)}.")
        for tool_name in req_set:
            if tool_name in self.max_calls and self.max_calls[tool_name] == 0:
                raise ValueError(f"Required tool '{tool_name}' cannot have max_calls=0.")
        for tool_name in forb_set:
            if tool_name in self.max_calls and self.max_calls[tool_name] > 0:
                raise ValueError(f"Forbidden tool '{tool_name}' cannot have max_calls > 0.")
        return self


class ScenarioVersionCreateRequest(BaseModel):
    """Payload to create an immutable scenario version (version_number is backend-assigned)."""

    model_config = ConfigDict(extra="forbid")

    business_context: dict[str, Any] = Field(default_factory=dict)
    input_payload: dict[str, Any]
    expected_outcome: dict[str, Any]
    expected_tools: ExpectedToolsSpec | None = None
    acceptance_criteria: list[AcceptanceCriterion] = Field(default_factory=list)
    mock_state_seed: dict[str, Any] = Field(default_factory=dict)
    environment_version_id: uuid.UUID
    timeout_seconds: int | None = Field(default=None, ge=1, le=600)
    policy_version_ids: list[uuid.UUID] = Field(default_factory=list)

    @field_validator("business_context", "input_payload", "expected_outcome", "mock_state_seed")
    @classmethod
    def validate_json_fields(cls, value: Any, info: Any) -> dict[str, Any]:
        """Validate JSON safety, depth, and size for structured object fields."""
        return validate_json_object(value, field_name=info.field_name)

    @field_validator("acceptance_criteria")
    @classmethod
    def reject_duplicate_criterion_codes(
        cls, items: list[AcceptanceCriterion]
    ) -> list[AcceptanceCriterion]:
        """Reject duplicate criterion_code values within the same scenario version."""
        seen: set[str] = set()
        for item in items:
            if item.criterion_code in seen:
                raise ValueError(f"Duplicate criterion_code '{item.criterion_code}'.")
            seen.add(item.criterion_code)
        return items

    @field_validator("policy_version_ids")
    @classmethod
    def reject_duplicate_policy_version_ids(cls, ids: list[uuid.UUID]) -> list[uuid.UUID]:
        """Reject duplicate policy_version_ids in a single request."""
        if len(set(ids)) != len(ids):
            raise ValueError("Duplicate policy_version_ids are not permitted.")
        return ids


class PolicyAssociationResponse(BaseModel):
    """Policy identity + exact immutable PolicyVersion bound to a ScenarioVersion."""

    policy_id: uuid.UUID
    policy_code: str
    policy_name: str
    policy_domain: str
    policy_is_active: bool
    policy_version_id: uuid.UUID
    version_number: int
    title: str
    description: str
    severity: str
    rule_type: str
    rule_config: dict[str, Any]
    created_at: datetime


class ScenarioVersionResponse(BaseModel):
    """Immutable scenario version response including associated policy versions."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    scenario_id: uuid.UUID
    version_number: int
    business_context: dict[str, Any]
    input_payload: dict[str, Any]
    expected_outcome: dict[str, Any]
    expected_tools: dict[str, Any] | list[Any] | None
    acceptance_criteria: list[dict[str, Any]]
    mock_state_seed: dict[str, Any]
    environment_version_id: uuid.UUID | None
    timeout_seconds: int | None
    created_by: uuid.UUID
    created_at: datetime
    policies: list[PolicyAssociationResponse] = Field(default_factory=list)


class PaginatedScenarioVersionsResponse(BaseModel):
    """Paginated list of immutable scenario versions."""

    items: list[ScenarioVersionResponse]
    total: int
    limit: int
    offset: int
