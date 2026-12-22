import json
from pathlib import Path
from typing import Any

import pytest
from core_helpers import valid_workflows
from hypothesis import given
from hypothesis import strategies as st
from jsonschema import Draft202012Validator
from pydantic import ValidationError

from flowforge_core.builtin import BUILTIN_TYPES
from flowforge_core.definition import WorkflowDefinition
from flowforge_core.json_values import MAX_DEPTH, parse_strictly
from flowforge_core.serialization import InvalidJsonError, parse_json, to_document, to_json
from flowforge_core.validation import validate_text

ARCHITECTURE = Path(__file__).parents[3] / "docs" / "architecture"
EXAMPLES = sorted((ARCHITECTURE / "examples").glob("*.json"))
SCHEMA = json.loads((ARCHITECTURE / "workflow-definition.schema.json").read_text(encoding="utf-8"))

NODE = {"id": "a", "type": "core.constant", "type_version": 1, "name": "A"}
EDGE = {"id": "e", "source": "a", "target": "b"}
HEAD = {"schema_version": 1, "id": "w", "version": 1, "name": "W"}

# Everything that both JSON and PostgreSQL can hold.
TEXT = st.text(st.characters(exclude_categories=["Cs"], exclude_characters="\0"), max_size=8)
JSON_VALUES = st.recursive(
    st.none()
    | st.booleans()
    | st.integers()
    | TEXT
    | st.floats(allow_nan=False, allow_infinity=False),
    lambda inner: st.lists(inner, max_size=3) | st.dictionaries(TEXT, inner, max_size=3),
    max_leaves=12,
)


def parse(**changes: Any) -> WorkflowDefinition:
    return parse_strictly(WorkflowDefinition, {**HEAD, "nodes": [NODE], **changes})


def test_defaults_are_filled_in() -> None:
    edge = to_document(parse(edges=[EDGE]))["edges"][0]
    assert (edge["source_port"], edge["target_port"]) == ("main", "main")
    assert to_document(parse())["description"] == ""


@pytest.mark.parametrize("field", list(HEAD))
def test_required_fields(field: str) -> None:
    rest = {key: value for key, value in HEAD.items() if key != field}
    with pytest.raises(ValidationError, match=field):
        parse_strictly(WorkflowDefinition, rest)


@pytest.mark.parametrize(
    "changes",
    [
        {"schema_version": 2},
        {"unknown": 1},
        {"id": "with space"},
        {"version": 0},
        {"version": 2**31},
        {"version": "1"},
        {"version": True},
        {"name": ""},
        {"name": "null \0 character"},
        {"description": "x" * 5001},
        {"metadata": []},
        {"metadata": {"deep": [{"x": "null \0 character"}]}},
        {"nodes": [{**NODE, "unknown": 1}]},
        {"nodes": [{**NODE, "id": ""}]},
        {"nodes": [{**NODE, "id": "a\n"}]},
        {"nodes": [{**NODE, "id": "a" * 65}]},
        {"nodes": [{**NODE, "type": "Core.constant"}]},
        {"nodes": [{**NODE, "type": "constant"}]},
        {"nodes": [{**NODE, "settings": {"x": [float("nan")]}}]},
        {"nodes": [{**NODE, "settings": {"x": float("inf")}}]},
        {"nodes": [{**NODE, "settings": {"key \0": 1}}]},
        {"edges": [{**EDGE, "id": "ü"}]},
        {"edges": [{**EDGE, "unknown": 1}]},
        {"edges": [{"source": "a", "target": "b"}]},
    ],
)
def test_refuses_what_is_malformed_or_cannot_be_stored(changes: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        parse(**changes)


@pytest.mark.parametrize("value", ["\ud800", {1: 2}, {1, 2}, b"bytes"])
def test_refuses_python_values_that_are_not_json(value: object) -> None:
    with pytest.raises(ValidationError):
        WorkflowDefinition.model_validate({**HEAD, "metadata": {"x": value}})


def test_limits_nesting() -> None:
    def nested(depth: int) -> Any:
        return {"x": nested(depth - 1)} if depth else 1

    parse(metadata=nested(MAX_DEPTH))
    with pytest.raises(ValidationError, match="nested deeper"):
        parse(metadata=nested(MAX_DEPTH + 1))


def test_limits_the_number_of_nodes_and_edges() -> None:
    parse(nodes=[NODE] * 10_000)
    with pytest.raises(ValidationError):
        parse(nodes=[NODE] * 10_001)
    with pytest.raises(ValidationError):
        parse(edges=[EDGE] * 50_001)


def test_errors_do_not_repeat_settings() -> None:
    with pytest.raises(ValidationError) as caught:
        parse(nodes=[{**NODE, "settings": {"key": "hunter2 \0"}}])
    assert "hunter2" not in str(caught.value)


def test_a_definition_cannot_be_changed() -> None:
    settings = {"list": [{"x": 1}]}
    definition = parse(nodes=[{**NODE, "settings": settings}])
    frozen: Any = definition.nodes[0].settings
    for change in (
        lambda: setattr(definition, "name", "other"),
        lambda: setattr(definition.nodes[0], "name", "other"),
        lambda: frozen.update(x=1),
        lambda: frozen["list"].append(1),
        lambda: frozen["list"][0].update(x=2),
    ):
        with pytest.raises((ValidationError, AttributeError, TypeError)):
            change()

    # The definition doesn't share anything with the input or the output either.
    settings["list"].clear()
    to_document(definition)["nodes"][0]["settings"]["list"].clear()
    assert to_document(definition)["nodes"][0]["settings"] == {"list": [{"x": 1}]}


@given(settings=st.dictionaries(TEXT, JSON_VALUES, max_size=4))
def test_every_storable_value_survives(settings: dict[str, Any]) -> None:
    original = parse(nodes=[{**NODE, "settings": settings}], metadata=settings)
    assert to_document(original)["nodes"][0]["settings"] == settings
    again = parse_strictly(WorkflowDefinition, parse_json(to_json(original)))
    assert again == original
    assert to_json(again) == to_json(original)


@given(valid_workflows())
def test_every_workflow_survives_and_fits_the_schema(definition: WorkflowDefinition) -> None:
    text = to_json(definition)
    assert parse_strictly(WorkflowDefinition, parse_json(text)) == definition
    Draft202012Validator(SCHEMA).validate(json.loads(text))


def test_the_order_of_keys_does_not_change_the_text() -> None:
    one = parse(metadata={"a": 1, "b": {"c": 1, "d": 2}})
    other = parse(metadata={"b": {"d": 2, "c": 1}, "a": 1})
    assert to_json(one) == to_json(other)


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ('{"a": hunter2}', "line 1, column 7"),
        ('{"a": {"b": 1, "b": 2}}', "same key twice"),
        (b"\xff\xfe\xfa", "UTF-8"),
        ("[" * 200_000, "too deeply"),
        ("1" * 5000, "too many digits"),
    ],
)
def test_unusable_json_is_explained(text: str | bytes, message: str) -> None:
    with pytest.raises(InvalidJsonError, match=message) as caught:
        parse_json(text)
    assert "hunter2" not in str(caught.value)


def test_the_published_schema_matches_the_code() -> None:
    generated = WorkflowDefinition.model_json_schema()
    Draft202012Validator.check_schema(SCHEMA)
    assert {**SCHEMA, **generated} == SCHEMA, (
        "run: uv run python packages/core/tools/write_schema.py"
    )


@pytest.mark.parametrize("path", EXAMPLES, ids=lambda path: path.stem)
def test_the_examples_are_valid(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    Draft202012Validator(SCHEMA).validate(json.loads(text))
    assert validate_text(text, BUILTIN_TYPES).issues == ()


def test_there_are_examples() -> None:
    assert len(EXAMPLES) >= 2
