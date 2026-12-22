"""What the built-in nodes do. docs/architecture/node-execution.md explains each of them.

A handler gets checked settings and inputs, and returns the data for each output port it uses. It
runs in a thread, has no access to the database, and must not change its inputs.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from flowforge_core.builtin import ConditionSettings, ConstantSettings, MapFieldsSettings
from flowforge_core.failures import FailureCode, NodeError
from flowforge_core.json_values import thaw


@dataclass(frozen=True)
class Task:
    """Everything that a handler may know."""

    settings: Any  # The settings model of the node type.
    inputs: Mapping[str, Any]  # By port. A port that accepts several connections has a list.
    run_input: Any


@dataclass(frozen=True)
class Handler:
    run: Callable[[Task], Mapping[str, Any]]
    # Whether trying again is harmless after an attempt whose outcome is unknown. False for
    # everything that has effects outside FlowForge and can't recognise a repetition.
    repeatable: bool


Handlers = Mapping[tuple[str, int], Handler]  # By name and version of the node type.


def _manual_start(task: Task) -> Mapping[str, Any]:
    return {"main": task.run_input}


def _constant(task: Task) -> Mapping[str, Any]:
    settings: ConstantSettings = task.settings
    return {"main": thaw(settings.value)}


def _pass_through(task: Task) -> Mapping[str, Any]:
    return {"main": task.inputs["main"]}


def _map_fields(task: Task) -> Mapping[str, Any]:
    settings: MapFieldsSettings = task.settings
    source = task.inputs["main"]
    return {"main": {new: _field(source, old) for new, old in settings.fields.items()}}


def _condition(task: Task) -> Mapping[str, Any]:
    source = task.inputs["main"]
    return {"true" if _is_met(task.settings, source) else "false": source}


def _merge(task: Task) -> Mapping[str, Any]:
    return {"main": task.inputs["main"]}


def _field(source: Mapping[str, Any], name: str) -> Any:
    if name not in source:
        raise NodeError(FailureCode.MISSING_INPUT, f"The input has no field {name!r}.")
    return source[name]


def _is_met(settings: ConditionSettings, source: Mapping[str, Any]) -> bool:
    if settings.operator == "exists":
        return settings.field in source
    value, expected = _field(source, settings.field), settings.value
    if settings.operator == "equals":
        return _equal(value, expected)
    if settings.operator == "not_equals":
        return not _equal(value, expected)
    if not _is_number(value) or not isinstance(expected, int | float):
        message = f"The field {settings.field!r} isn't a number, so it can't be compared."
        raise NodeError(FailureCode.INVALID_INPUT_TYPE, message)
    return bool(value > expected if settings.operator == "greater_than" else value < expected)


def _is_number(value: object) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _equal(left: Any, right: Any) -> bool:
    """Compare JSON values. In Python, true would equal 1. In JSON, only 1 and 1.0 are equal."""
    if isinstance(left, Mapping) and isinstance(right, Mapping):
        return left.keys() == right.keys() and all(_equal(left[key], right[key]) for key in left)
    if isinstance(left, list | tuple) and isinstance(right, list | tuple):
        return len(left) == len(right) and all(map(_equal, left, right))
    if isinstance(left, bool) or isinstance(right, bool):
        return left is right
    return bool(left == right)


BUILTIN_HANDLERS: Handlers = MappingProxyType(
    {
        ("core.manual_start", 1): Handler(_manual_start, repeatable=True),
        ("core.constant", 1): Handler(_constant, repeatable=True),
        ("core.pass_through", 1): Handler(_pass_through, repeatable=True),
        ("core.map_fields", 1): Handler(_map_fields, repeatable=True),
        ("core.condition", 1): Handler(_condition, repeatable=True),
        ("core.merge", 1): Handler(_merge, repeatable=True),
    }
)
