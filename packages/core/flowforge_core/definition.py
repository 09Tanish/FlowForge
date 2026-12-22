"""The workflow format. It is saved for good, so a breaking change needs a new schema_version."""

import math
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, JsonValue

DEFAULT_PORT = "main"


def _check_storable[T](value: T) -> T:
    """Refuse what JSON parsers let through and PostgreSQL can't store."""
    pending: list[Any] = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, dict):
            pending += [*item.keys(), *item.values()]
        elif isinstance(item, list):
            pending += item
        elif isinstance(item, float) and not math.isfinite(item):
            raise ValueError("numbers must be finite")
        elif isinstance(item, str) and any(c == "\0" or "\ud800" <= c <= "\udfff" for c in item):
            raise ValueError("text must not contain null characters or incomplete Unicode")
    return value


Identifier = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")]
TypeName = Annotated[str, Field(pattern=r"^[a-z0-9_]+(\.[a-z0-9_]+)*$", max_length=100)]
JsonObject = Annotated[dict[str, JsonValue], AfterValidator(_check_storable)]


class _Model(BaseModel):
    # Input is left out of error messages because settings can hold private values.
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class Node(_Model):
    id: Identifier
    type: TypeName
    type_version: int = Field(ge=1)
    name: Annotated[str, AfterValidator(_check_storable)] = Field(min_length=1, max_length=200)
    settings: JsonObject = Field(default_factory=dict)
    # For the editor and for fields of imported workflows. Never changes how a run behaves.
    metadata: JsonObject = Field(default_factory=dict)


class Edge(_Model):
    source: Identifier
    source_port: Identifier = DEFAULT_PORT
    target: Identifier
    target_port: Identifier = DEFAULT_PORT


class WorkflowDefinition(_Model):
    """Well formed, but not necessarily runnable: graph.find_problems() decides that."""

    schema_version: Literal[1]
    nodes: tuple[Node, ...] = Field(default=(), max_length=500)
    edges: tuple[Edge, ...] = Field(default=(), max_length=5000)
    metadata: JsonObject = Field(default_factory=dict)
