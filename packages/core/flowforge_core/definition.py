"""The workflow format. Published workflows are kept for good.

Changes follow docs/architecture/workflow-versioning.md.
"""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from flowforge_core.json_values import JsonObject, StorableText

SCHEMA_VERSION = 1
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
