"""The workflow formats. Published workflows are kept for good.

Changes follow docs/architecture/workflow-versioning.md. The models of a released format never
change. Format 2 adds retries and a deadline. The API accepts it only if it is told to.
"""

from collections.abc import Mapping
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from flowforge_core.json_values import JsonObject, StorableText, parse_strictly
from flowforge_core.retries import RetryPolicy

SCHEMA_VERSION = 1  # Of a workflow that doesn't say its version.
SCHEMA_VERSIONS = (1, 2)  # All that read_definition() knows.
MAX_DEADLINE_SECONDS = 2_592_000  # 30 days.
MAX_NODES = 10_000
MAX_EDGES = 50_000
DEFAULT_PORT = "main"

Identifier = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")]
TypeName = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$", max_length=100)]
Version = Annotated[int, Field(ge=1, le=2**31 - 1)]
Name = Annotated[StorableText, Field(min_length=1, max_length=200)]


class _Model(BaseModel):
    # Input stays out of error messages, because settings can hold private values.
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, hide_input_in_errors=True)


class Node(_Model):
    id: Identifier
    type: TypeName
    type_version: Version
    name: Name
    settings: JsonObject = Field(default_factory=dict, validate_default=True)
    metadata: JsonObject = Field(default_factory=dict, validate_default=True)


class Edge(_Model):
    id: Identifier
    source: Identifier
    source_port: Identifier = DEFAULT_PORT
    target: Identifier
    target_port: Identifier = DEFAULT_PORT


class WorkflowDefinition(_Model):
    """Well formed, but not necessarily runnable. validate_workflow() decides that."""

    schema_version: Literal[1]
    id: Identifier
    version: Version
    name: Name
    description: Annotated[StorableText, Field(max_length=5000)] = ""
    nodes: tuple[Node, ...] = Field(default=(), max_length=MAX_NODES)
    edges: tuple[Edge, ...] = Field(default=(), max_length=MAX_EDGES)
    metadata: JsonObject = Field(default_factory=dict, validate_default=True)


class NodeV2(Node):
    retry: RetryPolicy | None = None


class Limits(_Model):
    deadline_seconds: Annotated[int, Field(ge=1, le=MAX_DEADLINE_SECONDS)] | None = None


class WorkflowDefinitionV2(_Model):
    """Format 2: like format 1, with retries for each node and limits for each run."""

    schema_version: Literal[2]
    id: Identifier
    version: Version
    name: Name
    description: Annotated[StorableText, Field(max_length=5000)] = ""
    nodes: tuple[NodeV2, ...] = Field(default=(), max_length=MAX_NODES)
    edges: tuple[Edge, ...] = Field(default=(), max_length=MAX_EDGES)
    limits: Limits = Limits()
    metadata: JsonObject = Field(default_factory=dict, validate_default=True)


AnyDefinition = WorkflowDefinition | WorkflowDefinitionV2


def is_format_2(document: object) -> bool:
    version = document.get("schema_version") if isinstance(document, Mapping) else None
    return type(version) is int and version == 2  # noqa: PLR2004 - and not 2.0, which is refused


def read_definition(document: object) -> AnyDefinition:
    """Read a workflow of any known format, always as its own format. Raises ValidationError."""
    if is_format_2(document):
        return parse_strictly(WorkflowDefinitionV2, document)
    return parse_strictly(WorkflowDefinition, document)


def to_latest(definition: AnyDefinition) -> WorkflowDefinitionV2:
    """The same workflow in the latest format, for those who decide about it. Never save it.

    What is saved stays in its own format, because it is the evidence of what ran. Nothing is
    checked again: whatever is valid in format 1 is valid in format 2, without retries or deadline.
    """
    if isinstance(definition, WorkflowDefinitionV2):
        return definition
    nodes = tuple(NodeV2.model_construct(**node.__dict__) for node in definition.nodes)
    fields: dict[str, Any] = definition.__dict__ | {"schema_version": 2, "nodes": nodes}
    return WorkflowDefinitionV2.model_construct(**fields)
