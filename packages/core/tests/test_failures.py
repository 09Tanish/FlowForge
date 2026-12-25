from pathlib import Path

import pytest

from flowforge_core.failures import (
    DEFAULT_RETRY_CODES,
    FAILURE_RULES,
    FailureCategory,
    FailureCode,
    RunFailureCode,
    is_effect_unknown,
    is_retryable,
)

PAGE = Path(__file__).parents[3] / "docs" / "architecture" / "failure-classification.md"

# Written out a second time on purpose: a change of the rules has to be made twice.
# Code, category, may be retried, and whether nothing can have happened outside.
RULES = """
dependency_unavailable   temporary        default     nothing
rate_limited             temporary        default     nothing
service_failed           temporary        default     maybe
timeout                  timeout          default     maybe
node_failed              unexpected       on_request  maybe
authentication_failed    permanent        never       nothing
invalid_configuration    permanent        never       nothing
unsupported_node         permanent        never       nothing
internal_error           unexpected       never       maybe
missing_input            invalid_input    never       nothing
invalid_input_type       invalid_input    never       nothing
input_too_large          invalid_input    never       nothing
invalid_output           invalid_output   never       maybe
output_too_large         invalid_output   never       maybe
lease_lost               lost             never       maybe
recovery_limit_exceeded  lost             never       maybe
outcome_unknown          unknown_outcome  never       maybe
"""
ROWS = [line.split() for line in RULES.split("\n") if line]


def test_every_code_has_one_rule() -> None:
    assert [row[0] for row in ROWS] == list(FAILURE_RULES)
    assert FAILURE_RULES.keys() == set(FailureCode)
    assert {rule.category for rule in FAILURE_RULES.values()} == set(FailureCategory)


@pytest.mark.parametrize(("name", "category", "retry", "outside"), ROWS)
def test_the_rules(name: str, category: str, retry: str, outside: str) -> None:
    code = FailureCode(name)
    rule = FAILURE_RULES[code]
    assert (rule.category, rule.retry) == (category, retry)
    assert rule.nothing_happened == (outside == "nothing")

    in_doubt = code is FailureCode.OUTCOME_UNKNOWN
    assert is_effect_unknown(code, repeatable=True) == in_doubt
    assert is_effect_unknown(code, repeatable=False) == (outside == "maybe")
    assert is_retryable(code, repeatable=True) == (retry != "never")
    assert is_retryable(code, repeatable=False) == (retry != "never" and outside == "nothing")


def test_the_page_has_the_same_rules() -> None:
    lines = [line.split("|")[1:-1] for line in PAGE.read_text(encoding="utf-8").splitlines()]
    cells = [[cell.strip().strip("`") for cell in line] for line in lines]
    shown = [row[:4] for row in cells if len(row) == 7 and row[0] in set(FailureCode)]
    outside = {"nothing": "Nothing", "maybe": "Perhaps"}
    assert shown == [[*row[:3], outside[row[3]]] for row in ROWS]


def test_the_default_of_a_policy() -> None:
    expected = ("dependency_unavailable", "rate_limited", "service_failed", "timeout")
    assert expected == DEFAULT_RETRY_CODES


def test_the_deadline_is_a_failure_of_the_run_and_not_of_a_step() -> None:
    assert list(RunFailureCode) == ["deadline_exceeded"]
    assert not set(RunFailureCode) & set(FailureCode)
