import time
import tracemalloc
from collections.abc import Callable, Mapping
from typing import Any

import pytest

from flowforge_core.builtin import BUILTIN_TYPES
from flowforge_core.contracts import DataType, InputPort, NodeSettings, NodeType, OutputPort
from flowforge_core.definition import Node
from flowforge_core.failures import FailureCode, NodeError
from flowforge_core.serialization import canonical_json
from flowforge_engine.execution import execute_node
from flowforge_engine.handlers import BUILTIN_HANDLERS, Task


class Settings(NodeSettings):
    limit: int


CONTRACT = NodeType(
    name="test.node",
    version=1,
    title="Test",
    settings=Settings,
    inputs=(
        InputPort(name="main", data_type=DataType.OBJECT),
        InputPort(name="extra", data_type=DataType.NUMBER, required=False),
        InputPort(name="many", data_type=DataType.STRING, required=False, multiple=True),
    ),
    outputs=(OutputPort(name="main", data_type=DataType.OBJECT), OutputPort(name="any")),
)
RECEIVED: Mapping[str, list[Any]] = {"main": [{}]}


def execute(
    run: Callable[[Task], Mapping[str, Any]] = lambda _: {},
    received: Mapping[str, list[Any]] = RECEIVED,
    settings: Any = None,
) -> Mapping[str, Any]:
    node = Node(
        id="x", type="test.node", type_version=1, name="X", settings=settings or {"limit": 1}
    )
    handlers = {("test.node", 1): run}
    return execute_node(
        node, CONTRACT, handlers, received, run_input="input", operation="run/x", max_bytes=100
    )


def code(*args: Any, **options: Any) -> FailureCode:
    with pytest.raises(NodeError) as caught:
        execute(*args, **options)
    assert "private" not in caught.value.message
    return caught.value.code


def test_a_handler_gets_everything_by_port() -> None:
    seen: list[Task] = []

    def remember(task: Task) -> Mapping[str, Any]:
        seen.append(task)
        return {"main": {}, "any": None}

    received: Mapping[str, list[Any]] = {"main": [{"a": 1}], "many": ["b", "a"]}
    assert execute(remember, received) == {"main": {}, "any": None}
    assert seen == [
        Task(Settings(limit=1), {"main": {"a": 1}, "many": ["b", "a"]}, "input", "run/x")
    ]


def test_a_node_may_use_none_of_its_outputs() -> None:
    assert execute() == {}


@pytest.mark.parametrize(
    ("received", "expected"),
    [
        ({}, FailureCode.MISSING_INPUT),
        ({"main": []}, FailureCode.MISSING_INPUT),
        ({"main": ["private"]}, FailureCode.INVALID_INPUT_TYPE),
        ({"main": [{}], "extra": [True]}, FailureCode.INVALID_INPUT_TYPE),
        ({"main": [{}], "many": ["a", 1]}, FailureCode.INVALID_INPUT_TYPE),
    ],
)
def test_inputs_are_checked(received: Any, expected: FailureCode) -> None:
    assert code(received=received) is expected


def nested(depth: int) -> Any:
    value: Any = 1
    for _ in range(depth):
        value = [value]
    return value


@pytest.mark.parametrize(
    ("outputs", "expected"),
    [
        ({"unknown": 1}, FailureCode.INVALID_OUTPUT),
        ({"main": "private"}, FailureCode.INVALID_OUTPUT),
        ({"any": {"private"}}, FailureCode.INVALID_OUTPUT),
        ({"any": float("nan")}, FailureCode.INVALID_OUTPUT),
        ({"any": "private\0"}, FailureCode.INVALID_OUTPUT),
        ({"any": "private\ud800"}, FailureCode.INVALID_OUTPUT),
        ({"any": {1: "private"}}, FailureCode.INVALID_OUTPUT),
        ({"any": nested(65)}, FailureCode.INVALID_OUTPUT),
        ({"any": "x" * 99}, FailureCode.OUTPUT_TOO_LARGE),
        ({"any": "é" * 50}, FailureCode.OUTPUT_TOO_LARGE),
    ],
)
def test_outputs_are_checked(outputs: Any, expected: FailureCode) -> None:
    assert code(lambda _: outputs) is expected


def test_the_largest_output_is_allowed() -> None:
    assert execute(lambda _: {"any": "x" * 98}) == {"any": "x" * 98}  # And two quotes.


def test_an_object_is_measured_exactly() -> None:
    value: dict[str, Any] = {"a": "é" * 20, "b": [1, 2], "c": {"d": None}}
    value["e"] = "x" * (100 - len(canonical_json(value | {"e": ""}).encode()))
    assert len(canonical_json(value).encode()) == 100
    assert execute(lambda _: {"any": value}) == {"any": value}
    assert code(lambda _: {"any": value | {"e": f"{value['e']}x"}}) is FailureCode.OUTPUT_TOO_LARGE
    assert execute(lambda _: {"any": {}}) == {"any": {}}


def test_repeating_a_large_value_is_refused_quickly() -> None:
    """One valid node could keep the engine busy for 20 seconds and use 400 MiB."""
    large = "x" * 1_000_000
    node = Node(
        id="map",
        type="core.map_fields",
        type_version=1,
        name="Map",
        settings={"fields": {f"f{i}": "large" for i in range(200)}},
    )
    contract = BUILTIN_TYPES.latest("core.map_fields")
    received = {"main": [{"large": large}]}
    started = time.process_time()
    tracemalloc.start()
    with pytest.raises(NodeError) as caught:
        execute_node(
            node,
            contract,
            BUILTIN_HANDLERS,
            received,
            run_input=None,
            operation="run/map",
            max_bytes=1024 * 1024,
        )
    _, most = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert caught.value.code is FailureCode.OUTPUT_TOO_LARGE
    assert most < 20 * 1024 * 1024
    assert time.process_time() - started < 5


def test_invalid_settings() -> None:
    assert code(settings={"limit": "private"}) is FailureCode.INVALID_CONFIGURATION


def test_a_type_without_a_handler() -> None:
    node = Node(id="x", type="test.node", type_version=1, name="X", settings={"limit": 1})
    with pytest.raises(NodeError) as caught:
        execute_node(node, CONTRACT, {}, RECEIVED, run_input=None, operation="", max_bytes=100)
    assert caught.value.code is FailureCode.UNSUPPORTED_NODE
