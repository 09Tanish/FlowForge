import copy
import json
from pathlib import Path
from typing import Any

import pytest
from core_helpers import TYPES, document, valid_workflows, workflow
from hypothesis import given
from hypothesis import strategies as st

from flowforge_core.contracts import NodeRegistry
from flowforge_core.definition import WorkflowDefinition
from flowforge_core.issues import Issue, IssueCode, Severity, ValidationResult
from flowforge_core.serialization import to_document
from flowforge_core.validation import validate_document, validate_text, validate_workflow


def found(value: object) -> list[tuple[str, str]]:
    return [(issue.code.value, issue.path) for issue in validate_document(value, TYPES).issues]


def test_accepts_branches_joins_and_several_starts() -> None:
    value = document(
        "a:start b:branch c d e:start f:pair",
        "a>b", "b.yes>c", "b.no>d", "c>f.left", "d>f.right", "e>f.extra",
    )  # fmt: skip
    assert found(value) == []


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (document(""), [("empty_workflow", "")]),
        (document("a:start a:start"), [("duplicate_node_id", "/nodes/1/id")]),
        (document("a:start b:missing", "a>b"), [("unknown_node_type", "/nodes/1/type")]),
        (
            document("a:optional b", "a>b"),
            [("no_start", ""), ("unreachable_node", "/nodes/0"), ("unreachable_node", "/nodes/1")],
        ),
        (document("a b", "a>b"), [("no_start", ""), ("missing_input", "/nodes/0")]),
        (document("a:start b"), [("missing_input", "/nodes/1")]),
        (document("a:start b:pair", "a>b.extra"), [("missing_input", "/nodes/1")] * 2),
        (
            document("a:start b:optional c", "b>c"),
            [("unreachable_node", "/nodes/1"), ("unreachable_node", "/nodes/2")],
        ),
        (document("a:start b", "x>b"), [("unknown_source_node", "/edges/0/source")]),
        (document("a:start", "a>x"), [("unknown_target_node", "/edges/0/target")]),
        (document("a:start b", "a.x>b"), [("unknown_output_port", "/edges/0/source_port")]),
        (document("a:start b", "a>b.x"), [("unknown_input_port", "/edges/0/target_port")]),
        (document("a:start b:start", "a>b"), [("start_has_input", "/edges/0/target")]),
        (document("a:start b", "a>b", "b>b"), [("self_connection", "/edges/1")]),
        (
            document("a:start b", "b>b"),
            [("self_connection", "/edges/0"), ("missing_input", "/nodes/1")],
        ),
        (document("a:start b", "a>b", "a>b"), [("duplicate_connection", "/edges/1")]),
        (
            document("a:start b:start c:optional", "a>c", "b>c"),
            [("too_many_connections", "/edges/1")],
        ),
        (document("a:start b:number c:text", "a>b", "b>c"), [("incompatible_types", "/edges/1")]),
        (document("a:start b c d", "a>b", "b>c", "c>b", "c>d"), [("cycle", "/nodes/1")]),
        (document("a:start b c", "b>c", "c>b"), [("cycle", "/nodes/1")]),
    ],
)
def test_each_mistake_is_reported_once_where_it_was_made(
    value: dict[str, Any], expected: list[tuple[str, str]]
) -> None:
    assert found(value) == expected


def test_versions_of_node_types() -> None:
    value = document("a:old b:old c:old")
    for node, version in zip(value["nodes"], (1, 2, 3), strict=True):
        node["type_version"] = version
    outdated, unsupported = validate_document(value, TYPES).issues
    assert (outdated.code, outdated.severity) == ("outdated_node_version", Severity.WARNING)
    assert (unsupported.code, unsupported.hint) == ("unsupported_node_version", "Available: 1, 3.")
    del value["nodes"][1]
    assert validate_document(value, TYPES).is_valid


def test_settings_point_to_the_field_and_do_not_repeat_the_value() -> None:
    value = document("a:start b", "a>b")
    value["nodes"][1]["settings"] = {"limit": "hunter2", "a/b~c": 1}
    issues = validate_document(value, TYPES).issues
    assert [issue.path for issue in issues] == [
        "/nodes/1/settings/a~1b~0c",
        "/nodes/1/settings/limit",
    ]
    assert {issue.code for issue in issues} == {IssueCode.INVALID_SETTING}
    assert "hunter2" not in repr(issues)


def test_connections_of_an_ambiguous_node_are_not_judged() -> None:
    value = document("a:start b:branch b:start c", "a>b", "b.yes>c")
    assert found(value) == [("duplicate_node_id", "/nodes/2/id")]


def test_duplicate_edge_id() -> None:
    value = document("a:start b c", "a>b", "a>c")
    value["edges"][1]["id"] = "e1"
    assert found(value) == [("duplicate_edge_id", "/edges/1/id")]


def test_independent_problems_are_reported_together() -> None:
    value = document(
        "a:start b:branch c d e:missing f x y",
        "a>b", "b.maybe>c", "b.yes>d", "ghost>f", "x>y", "y>x",
    )  # fmt: skip
    value["nodes"][3]["settings"] = {"limit": None}
    value["nodes"][6]["name"] = ""  # x can't be read, and the rest is still checked.
    value["extra"] = 1
    assert found(value) == [
        ("unknown_output_port", "/edges/1/source_port"),
        ("unknown_source_node", "/edges/3/source"),
        ("invalid_format", "/extra"),
        ("invalid_setting", "/nodes/3/settings/limit"),
        ("unknown_node_type", "/nodes/4/type"),
        ("invalid_format", "/nodes/6/name"),
        ("cycle", "/nodes/7"),
    ]


def test_an_edge_that_cannot_be_read_does_not_cause_other_reports() -> None:
    value = document("a:start b", "a>b")
    del value["edges"][0]["target"]
    issue = validate_document(value, TYPES).issues[0]
    assert found(value) == [("invalid_format", "/edges/0/target")]
    assert (issue.nodes, issue.edges) == ((), ("e1",))


def test_a_node_without_usable_id_does_not_cause_other_reports() -> None:
    value = document("a:start b", "a>b")
    value["nodes"][0] = 1
    assert found(value) == [("invalid_format", "/nodes/0")]
    value["nodes"][0] = {"id": 1}
    assert {code for code, _ in found(value)} == {"invalid_format"}


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ([], ("invalid_format", "")),
        ({**document("a:start"), "nodes": {}}, ("invalid_format", "/nodes")),
        ({**document("a:start"), "edges": 1}, ("invalid_format", "/edges")),
        ({**document("a:start"), "metadata": {"x": float("nan")}}, ("invalid_format", "/metadata")),
        ({**document("a:start"), "metadata": {"x": {1}}}, ("invalid_format", "")),
        ({"schema_version": 2, "anything": 1}, ("unsupported_schema_version", "/schema_version")),
    ],
)
def test_unreadable_documents(value: object, expected: tuple[str, str]) -> None:
    assert found(value) == [expected]


def test_the_catalogue_lists_every_code() -> None:
    page = Path(__file__).parents[3] / "docs" / "architecture" / "graph-validation.md"
    text = page.read_text(encoding="utf-8")
    assert [code for code in IssueCode if f"`{code}`" not in text] == []


def test_text() -> None:
    assert validate_text(json.dumps(document("a:start")), TYPES) == ValidationResult()
    assert [issue.code for issue in validate_text("{", TYPES).issues] == ["invalid_json"]


def test_hints() -> None:
    def hints(value: object) -> list[str | None]:
        return [issue.hint for issue in validate_document(value, TYPES).issues]

    assert hints(document("alpha:start b", "alpah>b")) == ["Did you mean 'alpha'?"]
    assert hints(document("a:start b:stepp", "a>b")) == ["Did you mean 't.step'?"]
    assert hints(document("a:start b:branch c", "a>b", "b>c")) == ["Available: yes, no."]
    assert hints(document("a b", "a>b"))[0] == "Add one of these: t.old, t.start."
    assert validate_document(document("a:step"), NodeRegistry([])).issues[0].hint is None


def test_an_edge_names_the_nodes_an_editor_can_highlight() -> None:
    issue = validate_document(document("a:start", "a>x"), TYPES).issues[0]
    assert (issue.nodes, issue.edges) == (("a",), ("e1",))
    issue = validate_document(document("a:start b c", "a>b", "b>c", "c>b"), TYPES).issues[0]
    assert issue.nodes == ("b", "c")


def test_issues_are_sorted_by_position_not_by_text() -> None:
    def at(index: int) -> Issue:
        return Issue(IssueCode.MISSING_INPUT, "", ("nodes", index))

    assert ValidationResult.of([at(10), at(9)]).issues == (at(9), at(10))


@given(valid_workflows())
def test_generated_workflows_are_valid(definition: WorkflowDefinition) -> None:
    assert validate_workflow(definition, TYPES) == ValidationResult()


@given(valid_workflows(), st.data())
def test_a_loop_is_never_accepted(definition: WorkflowDefinition, data: st.DataObject) -> None:
    if not definition.edges:
        return
    value = to_document(definition)
    edge = data.draw(st.sampled_from(value["edges"]))
    source, target = edge["target"], edge["source"]
    back = TYPES.latest(next(n["type"] for n in value["nodes"] if n["id"] == source)).outputs[0]
    value["edges"].append(
        {"id": "back", "source": source, "source_port": back.name, "target": target}
    )
    result = validate_document(value, TYPES)
    assert IssueCode.CYCLE in {issue.code for issue in result.issues}
    assert not result.is_valid


JUNK: st.SearchStrategy[Any] = st.sampled_from(
    [None, 1, "", "a", "n0", "main", [], {}, {"id": "n0"}, float("inf"), "\ud800"]
)


@given(valid_workflows(max_nodes=5), st.data())
def test_damaged_documents_are_reported_and_never_crash(
    definition: WorkflowDefinition, data: st.DataObject
) -> None:
    value = to_document(definition)
    for _ in range(data.draw(st.integers(1, 3))):
        target: Any = value
        while True:
            keys = list(target) if isinstance(target, dict) else list(range(len(target)))
            if not keys:
                break
            key = data.draw(st.sampled_from(keys))
            if isinstance(target[key], dict | list) and data.draw(st.booleans()):
                target = target[key]
            elif data.draw(st.booleans()):
                target[key] = copy.deepcopy(data.draw(JUNK))
                break
            else:
                del target[key]
                break
    before = copy.deepcopy(value)
    result = validate_document(value, TYPES)
    assert validate_document(value, TYPES) == result
    assert repr(value) == repr(before)
    json.dumps([issue.path for issue in result.issues])


def test_order_of_nodes_and_edges_changes_only_the_places() -> None:
    one = workflow("a:start b c:missing", "a>b", "b>a", "b>c")
    other = one.model_copy(update={"nodes": one.nodes[::-1], "edges": one.edges[::-1]})
    issues = [validate_workflow(definition, TYPES).issues for definition in (one, other)]
    first, second = ({(i.code, i.nodes, i.edges) for i in some} for some in issues)
    assert first == second
