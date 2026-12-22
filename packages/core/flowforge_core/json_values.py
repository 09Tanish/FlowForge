"""JSON values that can't be changed and that PostgreSQL can store."""

import json
import math
from collections.abc import Mapping
from types import MappingProxyType
from typing import Annotated, Any

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    PlainSerializer,
    WithJsonSchema,
)

MAX_DEPTH = 64


def check_json_value(value: object) -> None:
    """Refuse what isn't JSON, and what JSON parsers let through although it can't be stored."""
    pending: list[tuple[object, int]] = [(value, 0)]
    while pending:  # Without recursion, because the depth isn't known yet.
        item, depth = pending.pop()
        if depth > MAX_DEPTH:
            raise ValueError(f"values must not be nested deeper than {MAX_DEPTH} levels")
        if isinstance(item, Mapping):
            for key, member in item.items():
                if not isinstance(key, str):
                    raise ValueError("object keys must be text")
                pending += [(key, depth), (member, depth + 1)]
        elif isinstance(item, list | tuple):
            pending += [(member, depth + 1) for member in item]
        elif isinstance(item, float):
            if not math.isfinite(item):
                raise ValueError("numbers must be finite")
        elif isinstance(item, str):
            if any(char == "\0" or "\ud800" <= char <= "\udfff" for char in item):
                raise ValueError("text must not contain null characters or incomplete Unicode")
        elif not (item is None or isinstance(item, bool | int)):
            raise ValueError("only JSON values are allowed")


def freeze(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType({key: freeze(member) for key, member in value.items()})
    if isinstance(value, list | tuple):
        return tuple(freeze(member) for member in value)
    return value


def thaw(value: Any) -> Any:
    """Return an ordinary copy, made of dicts and lists."""
    if isinstance(value, Mapping):
        return {key: thaw(member) for key, member in value.items()}
    if isinstance(value, list | tuple):
        return [thaw(member) for member in value]
    return value


def parse_strictly[Model: BaseModel](model: type[Model], value: object) -> Model:
    """Validate a JSON value under the strict rules for JSON, where a list is the only sequence."""
    return model.model_validate_json(json.dumps(thaw(value)))


def _checked[T](value: T) -> T:
    check_json_value(value)
    return value


StorableText = Annotated[str, AfterValidator(_checked)]
# Read-only at every level. Pydantic alone would leave the inner dicts and lists open to change.
JsonObject = Annotated[
    Mapping[str, Any],
    BeforeValidator(_checked),
    AfterValidator(freeze),
    PlainSerializer(thaw),
    WithJsonSchema({"type": "object", "additionalProperties": True}),
]
