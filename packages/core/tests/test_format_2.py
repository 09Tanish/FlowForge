"""Format 2: retries and a deadline. Nothing outside the core accepts it yet."""

import json
import random
from pathlib import Path
from typing import Any

import pytest
from core_helpers import TYPES, document, document_2, valid_workflows, workflow
from hypothesis import given
from hypothesis import strategies as st
from jsonschema import Draft202012Validator, ValidationError
from pydantic import ValidationError as FormatError
from simulation import random_document

from flowforge_core.builtin import BUILTIN_TYPES
from flowforge_core.definition import (
    Limits,
    WorkflowDefinition,
    WorkflowDefinitionV2,
    read_definition,
    to_latest,
)
from flowforge_core.issues import Severity
from flowforge_core.json_values import parse_strictly
from flowforge_core.planning import plan_execution
from flowforge_core.serialization import parse_json, to_document, to_json
from flowforge_core.validation import validate_document, validate_text

ARCHITECTURE = Path(__file__).parents[3] / "docs" / "architecture"
VALID = sorted((ARCHITECTURE / "examples" / "format-2").glob("*.json"))
INVALID = sorted((ARCHITECTURE / "examples" / "format-2" / "invalid").glob("*.json"))
SCHEMA = json.loads((ARCHITECTURE / "workflow-definition.v2.schema.json").read_text("utf-8"))
BOTH = (1, 2)
RETRY = {"max_retries": 3}
# What each invalid example is about. The page shows the same.
PROBLEMS = {
    "author-overrides-the-contract": ["invalid_format /nodes/1/retry/repeatable"],
    "codes-that-can-not-be-retried": [
        "unknown_failure_code /nodes/1/retry/on/0",
        "failure_not_retryable /nodes/1/retry/on/1",
    ],
    "maximum-below-first-delay": ["invalid_format /nodes/1/retry/max_delay_seconds"],
    "no-number-of-retries": ["invalid_format /nodes/1/retry/max_retries"],
    "no-time-for-the-first-retry": ["invalid_format /nodes/1/retry/give_up_after_seconds"],
    "retry-in-format-1": ["invalid_format /nodes/1/retry"],
    "several-mistakes": [
        "invalid_format /limits/deadline_seconds",
        "invalid_format /nodes/1/retry/attempts",
        "invalid_format /nodes/1/retry/jitter",
        "invalid_format /nodes/1/retry/max_retries",
        "invalid_format /nodes/1/retry/multiplier",
        "invalid_format /nodes/1/retry/on",
    ],
    "too-many-retries": ["invalid_format /nodes/1/retry/max_retries"],
    "without-effect": ["retry_without_effect /nodes/1/retry"],
}


def problems(text: str) -> list[str]:
    result = validate_text(text, BUILTIN_TYPES, formats=BOTH)
    return [f"{issue.code} {issue.path}" for issue in result.issues]


def test_the_published_schema_matches_the_code() -> None:
    Draft202012Validator.check_schema(SCHEMA)
    generated = WorkflowDefinitionV2.model_json_schema()
    assert {**SCHEMA, **generated} == SCHEMA, (
        "run: uv run python packages/core/tools/write_schema.py"
    )


@pytest.mark.parametrize("path", VALID, ids=lambda path: path.stem)
def test_the_valid_examples(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    Draft202012Validator(SCHEMA).validate(json.loads(text))
    assert problems(text) == []
    definition = read_definition(parse_json(text))
    assert plan_execution(definition, BUILTIN_TYPES).definition is definition


@pytest.mark.parametrize("path", INVALID, ids=lambda path: path.stem)
def test_the_invalid_examples(path: Path) -> None:
    text, expected = path.read_text(encoding="utf-8"), PROBLEMS[path.stem]
    assert problems(text) == expected
    page = (ARCHITECTURE / "workflow-definition.md").read_text(encoding="utf-8")
    (row,) = (line for line in page.splitlines() if f"/invalid/{path.name})" in line)
    for problem in expected:
        code, place = problem.split()
        assert f"`{code}`" in row and f"`{place}`" in row
    # The JSON Schema can compare neither two fields nor a code with a list that will grow.
    only_in_code = {
        "codes-that-can-not-be-retried",
        "maximum-below-first-delay",
        "no-time-for-the-first-retry",
        "without-effect",
    }
    if path.stem not in only_in_code:
        with pytest.raises(ValidationError):
            Draft202012Validator(SCHEMA).validate(json.loads(text))


def test_there_are_examples_of_everything() -> None:
    assert len(VALID) >= 2
    assert {path.stem for path in INVALID} == PROBLEMS.keys()


# Which format is accepted


def test_format_2_has_to_be_asked_for() -> None:
    """The API never asks for it, so it refuses it just as before."""
    for value in (document_2("a:start", retry=RETRY), document("a:start") | {"schema_version": 2}):
        (issue,) = validate_document(value, TYPES).issues
        assert (issue.code, issue.path) == ("unsupported_schema_version", "/schema_version")
        assert issue.message == "Version 2 of the workflow format isn't supported."
        assert issue.hint == "This release reads version 1."
        assert validate_document(value, TYPES, formats=BOTH).is_valid
        with pytest.raises(FormatError):
            parse_strictly(WorkflowDefinition, value)


def test_every_other_version_is_refused() -> None:
    for version in (0, 3, -1):
        value = document("a:start") | {"schema_version": version}
        (issue,) = validate_document(value, TYPES, formats=BOTH).issues
        assert issue.code == "unsupported_schema_version"
        assert issue.hint == "This release reads versions 1 and 2."
    unreadable: tuple[Any, ...] = ("2", 2.0, None, [2])
    for other in unreadable:
        value = document("a:start") | {"schema_version": other}
        assert not validate_document(value, TYPES, formats=BOTH).is_valid


@pytest.mark.parametrize("name", ["retry", "limits"])
def test_format_1_has_no_field_of_format_2(name: str) -> None:
    value = document("a:start")
    place = value["nodes"][0] if name == "retry" else value
    for content in (None, {}, RETRY):
        place[name] = content
        result = validate_document(value, TYPES, formats=BOTH)
        assert [issue.code for issue in result.issues] == ["invalid_format"]
        assert (result.issues[0].path or "").endswith(name)


def test_unknown_fields_are_refused_everywhere() -> None:
    def spoiled(change: str) -> dict[str, Any]:
        value = document_2("a:start", deadline=60)
        places = {"": value, "node": value["nodes"][0], "limits": value["limits"]}
        if change == "retry":
            places["retry"] = value["nodes"][0]["retry"] = dict(RETRY)
        places[change]["surprise"] = 1
        return value

    for place in ("", "node", "limits", "retry"):
        (issue,) = validate_document(spoiled(place), TYPES, formats=BOTH).issues
        assert issue.code == "invalid_format" and str(issue.path).endswith("/surprise")


# Checking


def issues_of(node: str, *codes: str) -> list[tuple[str, str, str | None]]:
    retry = RETRY | {"on": list(codes)}
    value = document_2(f"a:start b:{node}", "a>b", retry=None)
    value["nodes"][1]["retry"] = retry
    result = validate_document(value, TYPES, formats=BOTH)
    assert result.is_valid == all(i.severity is Severity.WARNING for i in result.issues)
    return [(issue.code, issue.message, issue.hint) for issue in result.issues]


def test_a_code_has_to_exist_and_to_be_retryable() -> None:
    assert issues_of("load", "service_failed", "timeuot", "outcome_unknown") == [
        ("unknown_failure_code", "No step can fail with 'timeuot'.", "Did you mean 'timeout'?"),
        (
            "failure_not_retryable",
            "A step is never tried again after 'outcome_unknown'.",
            "Remove this code.",
        ),
    ]


def test_a_policy_without_effect_is_a_warning() -> None:
    assert issues_of("load", "service_failed") == []
    assert issues_of("step", "node_failed", "service_failed") == [
        (
            "retry_without_effect",
            "'b' is never tried again after these failures, because it has effects outside"
            " FlowForge.",
            "This node has none.",
        )
    ]
    assert issues_of("pay", "rate_limited", "timeout") == []
    ((code, message, hint),) = issues_of("pay", "timeout", "service_failed")
    assert code == "retry_without_effect"
    assert hint == "Available: dependency_unavailable, rate_limited."
    assert "has effects outside FlowForge" in message
    (example,) = (path for path in INVALID if path.stem == "without-effect")
    (issue,) = validate_text(example.read_bytes(), BUILTIN_TYPES, formats=BOTH).issues
    assert issue.message == (
        "'load' is never tried again after these failures, because it can't fail that way."
    )


def test_a_type_that_is_unknown_does_not_hide_wrong_codes() -> None:
    codes = [code for code, _, _ in issues_of("nothing", "timeuot")]
    assert codes == ["unknown_failure_code", "unknown_node_type"]
    assert [code for code, _, _ in issues_of("nothing", "timeout")] == ["unknown_node_type"]


def test_problems_next_to_an_unreadable_part_are_still_found() -> None:
    value = document_2("a:start b:load c:load", "a>b", "a>c", retry=RETRY | {"on": ["wrong"]})
    value["nodes"][0]["retry"] = {"max_retries": 0}
    result = validate_document(value, TYPES, formats=BOTH)
    assert [f"{issue.code} {issue.path}" for issue in result.issues] == [
        "invalid_format /nodes/0/retry/max_retries",
        "unknown_failure_code /nodes/1/retry/on/0",
        "unknown_failure_code /nodes/2/retry/on/0",
    ]


# Reading and writing


def test_the_text_is_always_the_same() -> None:
    value = document_2("a:start", retry=RETRY, deadline=60)
    turned = dict(reversed(value.items()))
    texts = {to_json(read_definition(entry)) for entry in (value, turned)}
    (text,) = texts
    again = read_definition(parse_json(text))
    assert isinstance(again, WorkflowDefinitionV2)
    assert to_json(again) == text
    written = to_document(again)
    assert written["limits"] == {"deadline_seconds": 60}
    # All defaults are written down, so that later releases can't change what was published.
    assert written["nodes"][0]["retry"] == {
        "max_retries": 3,
        "initial_delay_seconds": 5,
        "max_delay_seconds": 300,
        "multiplier": 2,
        "jitter": "full",
        "give_up_after_seconds": 3600,
        "on": ["dependency_unavailable", "rate_limited", "service_failed", "timeout"],
    }


@given(st.randoms(use_true_random=False))
def test_every_workflow_survives_and_fits_the_schema(rng: random.Random) -> None:
    value = random_document(rng)
    definition = read_definition(value)
    text = to_json(definition)
    assert read_definition(parse_json(text)) == definition
    Draft202012Validator(SCHEMA).validate(json.loads(text))
    result = validate_document(value, TYPES, formats=BOTH)
    assert {issue.code for issue in result.issues} <= {"retry_without_effect"}


@given(valid_workflows())
def test_format_1_is_read_as_format_2_only_in_memory(old: WorkflowDefinition) -> None:
    before = to_json(old)
    new = to_latest(old)
    assert to_json(old) == before
    same: dict[str, Any] = to_document(old) | {
        "schema_version": 2,
        "limits": {"deadline_seconds": None},
    }
    same["nodes"] = [node | {"retry": None} for node in same["nodes"]]
    assert to_document(new) == same
    # Nothing was checked again, but the result is what checking would give.
    assert read_definition(to_document(new)) == new
    assert to_latest(new) is new
    plans = [plan_execution(definition, TYPES) for definition in (old, new)]
    assert plans[0].order == plans[1].order
    assert plans[0].definition == plans[1].definition


def test_a_policy_can_not_be_changed_after_reading() -> None:
    definition = read_definition(document_2("a:start", retry=RETRY, deadline=60))
    assert isinstance(definition, WorkflowDefinitionV2)
    node = definition.nodes[0]
    assert node.retry
    changes: tuple[tuple[Any, str], ...] = (
        (node, "retry"), (node.retry, "max_retries"), (definition.limits, "deadline_seconds"),
    )  # fmt: skip
    for target, name in changes:
        with pytest.raises(FormatError):
            setattr(target, name, 1)
    metadata: Any = definition.metadata  # It wasn't in the document.
    with pytest.raises((AttributeError, TypeError)):
        metadata["x"] = 1


@pytest.mark.parametrize("seconds", [1, 2_592_000, None])
def test_deadlines(seconds: int | None) -> None:
    assert parse_strictly(Limits, {"deadline_seconds": seconds}).deadline_seconds == seconds


@pytest.mark.parametrize("seconds", [0, -1, 2_592_001, 1.5, "60", True])
def test_impossible_deadlines(seconds: Any) -> None:
    with pytest.raises(FormatError):
        parse_strictly(Limits, {"deadline_seconds": seconds})


def test_no_limits_is_the_default() -> None:
    value = document_2("a:start")
    del value["limits"], value["nodes"][0]["retry"]
    definition = read_definition(value)
    assert isinstance(definition, WorkflowDefinitionV2)
    assert (definition.limits, definition.nodes[0].retry) == (Limits(), None)
    assert to_latest(workflow("a:start")).limits == Limits()
