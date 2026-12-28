from copy import deepcopy
from typing import Any

import pytest

from flowforge_core.builtin import BUILTIN_TYPES
from flowforge_core.definition import Node
from flowforge_core.failures import FailureCode, NodeError
from flowforge_engine.execution import execute_node
from flowforge_engine.handlers import BUILTIN_HANDLERS

NOTHING: dict[str, list[Any]] = {}


def execute(
    kind: str,
    *arrived: Any,
    settings: dict[str, Any] | None = None,
    run_input: Any = None,
    max_bytes: int = 1024,
) -> dict[str, Any]:
    """Run a built-in node as the worker does, and check that it leaves its input alone."""
    node = Node(id="x", type=f"core.{kind}", type_version=1, name="X", settings=settings or {})
    received = {"main": list(arrived)} if arrived else NOTHING
    before = deepcopy((received, run_input))
    outputs = execute_node(
        node,
        BUILTIN_TYPES.latest(node.type),
        BUILTIN_HANDLERS,
        received,
        run_input=run_input,
        operation="run/x",
        max_bytes=max_bytes,
    )
    assert (received, run_input) == before
    return dict(outputs)


def failure(kind: str, *arrived: Any, **options: Any) -> NodeError:
    with pytest.raises(NodeError) as caught:
        execute(kind, *arrived, **options)
    return caught.value


def test_every_built_in_type_has_a_handler() -> None:
    assert set(BUILTIN_HANDLERS) == {
        (name, version) for name in BUILTIN_TYPES.names for version in BUILTIN_TYPES.versions(name)
    }


def test_manual_start_passes_on_the_input_of_the_run() -> None:
    assert execute("manual_start", run_input={"a": [1, None]}) == {"main": {"a": [1, None]}}


@pytest.mark.parametrize("value", [None, False, 0, "", "text", 1.5, [], {"a": {"b": [1, 2]}}])
def test_constant_ignores_its_input(value: object) -> None:
    result = execute("constant", {"other": 1}, settings={"value": value})
    assert result == {"main": value}
    assert type(result["main"]) is type(value)  # Plain lists and dicts, ready to be saved.


@pytest.mark.parametrize("value", [None, False, [1], {"a": 1}])
def test_pass_through_returns_its_input(value: object) -> None:
    assert execute("pass_through", value) == {"main": value}


def test_map_fields_chooses_and_renames() -> None:
    fields = {"order": "number", "again": "number", "nothing": "empty"}
    source = {"number": "A-1", "empty": None, "secret": "not chosen"}
    expected = {"order": "A-1", "again": "A-1", "nothing": None}
    assert execute("map_fields", source, settings={"fields": fields}) == {"main": expected}


def test_map_fields_fails_if_a_field_is_missing() -> None:
    error = failure("map_fields", {"a": "private"}, settings={"fields": {"x": "a", "y": "gone"}})
    assert error.code is FailureCode.MISSING_INPUT
    assert error.message == "The input has no field 'gone'."


def test_merge_keeps_the_order_and_null() -> None:
    assert execute("merge", 3, None, [1]) == {"main": [3, None, [1]]}


def condition(value: object, operator: str, expected: object = None) -> str:
    settings = {"field": "x", "operator": operator}
    if operator != "exists":
        settings |= {"value": expected}  # type: ignore[dict-item]
    source = {"x": value}
    ((port, data),) = execute("condition", source, settings=settings).items()
    assert data == source
    return port


@pytest.mark.parametrize(
    ("value", "operator", "expected", "port"),
    [
        (None, "exists", None, "true"),
        (5, "equals", 5, "true"),
        (5, "equals", 5.0, "true"),
        ("5", "equals", 5, "false"),
        (True, "equals", 1, "false"),
        (0, "equals", False, "false"),
        (False, "equals", False, "true"),
        (None, "equals", None, "true"),
        ({"a": [1, True]}, "equals", {"a": [1, True]}, "true"),
        ({"a": [1, True]}, "equals", {"a": [1, 1]}, "false"),
        ([1, 2], "equals", [1], "false"),
        ({"a": 1}, "equals", {"b": 1}, "false"),
        (5, "not_equals", 5, "false"),
        (True, "not_equals", 1, "true"),
        (1001, "greater_than", 1000, "true"),
        (1000, "greater_than", 1000, "false"),
        (999.5, "less_than", 1000, "true"),
        (1000, "less_than", 1000, "false"),
        (2**60 + 1, "greater_than", 2**60, "true"),
    ],
)
def test_condition(value: object, operator: str, expected: object, port: str) -> None:
    assert condition(value, operator, expected) == port


def test_condition_exists_is_false_for_a_missing_field() -> None:
    settings = {"field": "gone", "operator": "exists"}
    assert execute("condition", {"x": 1}, settings=settings) == {"false": {"x": 1}}


@pytest.mark.parametrize("operator", ["equals", "not_equals", "greater_than", "less_than"])
def test_condition_fails_if_the_field_is_missing(operator: str) -> None:
    error = failure("condition", {}, settings={"field": "x", "operator": operator, "value": 1})
    assert error.code is FailureCode.MISSING_INPUT


@pytest.mark.parametrize("value", ["1001", True, None, [1001]])
def test_condition_compares_only_numbers(value: object) -> None:
    settings = {"field": "x", "operator": "greater_than", "value": 1}
    error = failure("condition", {"x": value}, settings=settings)
    assert error.code is FailureCode.INVALID_INPUT_TYPE
    assert "1001" not in error.message


def test_handlers_report_exactly_the_failures_of_their_contract() -> None:
    """Retry policies are checked against these lists. The worker checks the size of inputs."""
    settings: dict[str, dict[str, Any]] = {
        "constant": {"value": "x" * 30},
        "map_fields": {"fields": {"a": "x"}},
        "condition": {"field": "x", "operator": "greater_than", "value": 1},
    }
    arrived: list[Any] = [None, 1, "x" * 30, [], {}, {"x": 2}, {"x": "2"}, {"x": "x" * 30}]
    assert {name for name, _ in BUILTIN_HANDLERS} == set(BUILTIN_TYPES.names)
    # The others are checked in test_connectors.py.
    for name in (name for name in BUILTIN_TYPES.names if name.startswith("core.")):
        kind = name.removeprefix("core.")
        contract = BUILTIN_TYPES.latest(name)
        assert contract is not None
        found = set()
        for value in arrived:
            inputs = (value,) if contract.inputs else ()
            options = {"settings": settings.get(kind), "run_input": value, "max_bytes": 30}
            try:
                execute(kind, *inputs, **options)
            except NodeError as error:
                found.add(error.code)
        if name == "core.pass_through":  # It returns what another step was allowed to save.
            found.discard(FailureCode.OUTPUT_TOO_LARGE)
        assert found == contract.failures - {FailureCode.INPUT_TOO_LARGE}, name
