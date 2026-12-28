from typing import Any

import pytest
from pydantic import ValidationError

from flowforge_core.builtin import BUILTIN_TYPES
from flowforge_core.contracts import DataType, InputPort, NodeRegistry, NodeType, OutputPort
from flowforge_core.json_values import parse_strictly


def test_types_connect_if_they_are_equal_or_one_is_any() -> None:
    allowed = {(a, b) for a in DataType for b in DataType if a.can_feed(b)}
    expected = {(a, a) for a in DataType}
    expected |= {(a, DataType.ANY) for a in DataType} | {(DataType.ANY, a) for a in DataType}
    assert allowed == expected


@pytest.mark.parametrize(
    ("value", "types"),
    [
        ({}, {DataType.OBJECT}),
        ([], {DataType.ARRAY}),
        ("1", {DataType.STRING}),
        (1, {DataType.NUMBER}),
        (1.5, {DataType.NUMBER}),
        (True, {DataType.BOOLEAN}),
        (None, set()),
    ],
)
def test_data_has_exactly_one_type_besides_any(value: object, types: set[DataType]) -> None:
    assert {kind for kind in DataType if kind.accepts(value)} == types | {DataType.ANY}


def test_a_contract_refuses_two_ports_with_one_name() -> None:
    with pytest.raises(ValueError, match="same name"):
        NodeType("t.x", 1, "X", inputs=(InputPort("a"), InputPort("a")))
    with pytest.raises(ValueError, match="same name"):
        NodeType("t.x", 1, "X", outputs=(OutputPort("a"), OutputPort("a")))
    NodeType("t.x", 1, "X", inputs=(InputPort("a"),), outputs=(OutputPort("a"),))


def test_a_registry_keeps_versions_apart() -> None:
    newer, older = NodeType("t.x", 2, "New"), NodeType("t.x", 1, "Old")
    registry = NodeRegistry([newer, older])
    assert list(registry.versions("t.x").items()) == [(1, older), (2, newer)]
    assert registry.latest("t.x") is newer
    assert registry.versions("t.y") == {}
    with pytest.raises(ValueError, match="registered twice"):
        NodeRegistry([newer, newer])
    versions: Any = registry.versions("t.x")
    with pytest.raises(TypeError):
        versions[3] = newer


def test_the_builtin_types() -> None:
    """A change here changes workflows that people have saved. Add a version instead."""
    ports = {
        name: (
            [(p.name, p.data_type.value, p.required, p.multiple) for p in latest.inputs],
            [(p.name, p.data_type.value) for p in latest.outputs],
        )
        for name in BUILTIN_TYPES.names
        for latest in [BUILTIN_TYPES.latest(name)]
    }
    assert ports == {
        "core.condition": (
            [("main", "object", True, False)],
            [("true", "object"), ("false", "object")],
        ),
        "core.constant": ([("main", "any", True, False)], [("main", "any")]),
        "core.manual_start": ([], [("main", "any")]),
        "core.map_fields": ([("main", "object", True, False)], [("main", "object")]),
        "core.merge": ([("main", "any", True, True)], [("main", "array")]),
        "core.pass_through": ([("main", "any", True, False)], [("main", "any")]),
        "data.combine": ([("main", "object", True, True)], [("main", "object")]),
        "data.filter": ([("main", "array", True, False)], [("main", "array")]),
        "data.get": ([("main", "any", True, False)], [("main", "any")]),
        "data.set_fields": ([("main", "object", True, False)], [("main", "object")]),
        "http.fetch": ([("main", "any", True, False)], [("main", "object")]),
        "http.send": ([("main", "any", True, False)], [("main", "object")]),
    }
    assert [n for n in BUILTIN_TYPES.names if BUILTIN_TYPES.latest(n).is_start] == [
        "core.manual_start"
    ]


@pytest.mark.parametrize(
    ("name", "settings", "accepted"),
    [
        ("manual_start", {}, True),
        ("manual_start", {"x": 1}, False),
        ("constant", {"value": None}, True),
        ("constant", {"value": {"deep": [1]}}, True),
        ("constant", {}, False),
        ("map_fields", {"fields": {"to": "from"}}, True),
        ("map_fields", {"fields": {}}, False),
        ("map_fields", {"fields": {"to": 1}}, False),
        ("condition", {"field": "a", "operator": "exists"}, True),
        ("condition", {"field": "a", "operator": "exists", "value": None}, False),
        ("condition", {"field": "a", "operator": "equals", "value": None}, True),
        ("condition", {"field": "a", "operator": "equals"}, False),
        ("condition", {"field": "a", "operator": "greater_than", "value": 1.5}, True),
        ("condition", {"field": "a", "operator": "greater_than", "value": "1"}, False),
        ("condition", {"field": "a", "operator": "less_than", "value": True}, False),
        ("condition", {"field": "a", "operator": "matches", "value": "x"}, False),
    ],
)
def test_builtin_settings(name: str, settings: dict[str, Any], accepted: bool) -> None:
    model = BUILTIN_TYPES.latest(f"core.{name}").settings
    if accepted:
        parse_strictly(model, settings)
    else:
        with pytest.raises(ValidationError):
            parse_strictly(model, settings)
