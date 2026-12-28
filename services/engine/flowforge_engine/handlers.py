"""What the built-in nodes do. docs/architecture/node-execution.md explains each of them.

A handler gets checked settings and inputs, and returns the data for each output port it uses. It
runs in a thread, has no access to the database, and must not change its inputs. Its contract in
flowforge_core says whether it may be repeated, and which failures it can report.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

from flowforge_core.builtin import ConditionSettings, ConstantSettings, MapFieldsSettings
from flowforge_core.connectors import FilterSettings, GetSettings, SetFieldsSettings
from flowforge_core.failures import FailureCode, NodeError
from flowforge_core.json_values import thaw
from flowforge_core.paths import find
from flowforge_engine.connectors import Context, http_request


@dataclass(frozen=True)
class Task:
    """Everything that a handler may know."""

    settings: Any  # The settings model of the node type.
    inputs: Mapping[str, Any]  # By port. A port that accepts several connections has a list.
    run_input: Any
    # The same for every attempt, so that a service can recognise a repetition. That is all it does:
    # it never proves that something outside FlowForge happened, or that it happened once.
    operation: str
    context: Context = field(default_factory=Context, compare=False)  # For connectors.


Handler = Callable[[Task], Mapping[str, Any]]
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


def _http(task: Task) -> Mapping[str, Any]:
    value = task.inputs["main"]
    return {"main": http_request(task.settings, task.context, value, task.operation)}


def _set_fields(task: Task) -> Mapping[str, Any]:
    settings: SetFieldsSettings = task.settings
    source = task.inputs["main"]
    copied = {new: _at(source, path) for new, path in settings.paths.items()}
    return {"main": {**source, **thaw(settings.values), **copied}}


def _filter(task: Task) -> Mapping[str, Any]:
    settings: FilterSettings = task.settings
    return {"main": [item for item in task.inputs["main"] if _matches(settings, item)]}


def _matches(settings: FilterSettings, item: Any) -> bool:
    found, value = find(item, settings.path)
    if settings.operator == "exists" or not found:
        return found and settings.operator == "exists"
    return _compare(value, settings.operator, settings.value, settings.path)


def _combine(task: Task) -> Mapping[str, Any]:
    return {"main": {key: value for part in task.inputs["main"] for key, value in part.items()}}


def _get(task: Task) -> Mapping[str, Any]:
    settings: GetSettings = task.settings
    source = task.inputs["main"]
    if "default" in settings.model_fields_set and not find(source, settings.path)[0]:
        return {"main": thaw(settings.default)}
    return {"main": _at(source, settings.path)}


def _at(source: Any, path: str) -> Any:
    found, value = find(source, path)
    if not found:
        raise NodeError(FailureCode.MISSING_INPUT, f"The input has nothing at {path!r}.")
    return value


def _field(source: Mapping[str, Any], name: str) -> Any:
    if name not in source:
        raise NodeError(FailureCode.MISSING_INPUT, f"The input has no field {name!r}.")
    return source[name]


def _is_met(settings: ConditionSettings, source: Mapping[str, Any]) -> bool:
    if settings.operator == "exists":
        return settings.field in source
    value = _field(source, settings.field)
    return _compare(value, settings.operator, settings.value, settings.field)


def _compare(value: Any, operator: str, expected: Any, name: str) -> bool:
    if operator == "equals":
        return _equal(value, expected)
    if operator == "not_equals":
        return not _equal(value, expected)
    if not _is_number(value) or not isinstance(expected, int | float):
        message = f"The field {name!r} isn't a number, so it can't be compared."
        raise NodeError(FailureCode.INVALID_INPUT_TYPE, message)
    return bool(value > expected if operator == "greater_than" else value < expected)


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
        ("core.manual_start", 1): _manual_start,
        ("core.constant", 1): _constant,
        ("core.pass_through", 1): _pass_through,
        ("core.map_fields", 1): _map_fields,
        ("core.condition", 1): _condition,
        ("core.merge", 1): _merge,
        ("http.fetch", 1): _http,
        ("http.send", 1): _http,
        ("data.set_fields", 1): _set_fields,
        ("data.filter", 1): _filter,
        ("data.combine", 1): _combine,
        ("data.get", 1): _get,
    }
)
