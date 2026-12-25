"""Format 1 behaves exactly as before Phase 2C.1. compatibility.py explains how this is compared."""

import json
import random
from collections import Counter

import pytest
from compatibility import ACCEPTED, ROOT, STATES, Comparison, accepted_file, both, compare
from core_helpers import TYPES, workflow
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from flowforge_core import planning
from flowforge_core.failures import FailureCode
from flowforge_core.retries import FinalReason
from flowforge_core.states import RunState, StepState

SCHEMA = "docs/architecture/workflow-definition.schema.json"
NEW_STATES = {"waiting", "reused"}
NEW_CODES = {"dependency_unavailable", "rate_limited", "service_failed", "authentication_failed"}


@settings(max_examples=100, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.randoms(use_true_random=False))
def test_both_cores_give_the_same_answers(rng: random.Random) -> None:
    Comparison(rng, Counter()).workflow()


def test_the_comparison_reaches_every_answer() -> None:
    stats = compare(seed=1, share=0, shares=1, workflows=500)
    expected = {
        "event: answered", "event: conflicting_result", "event: illegal_transition",
        "event: unknown_attempt", "event: unknown_output", "event: unknown_step",
        "check of a saved state: inconsistent_state", "check of a saved state: answered",
        "reading: refused", "reading: answered", "graph: answered", "graph: refused",
    }  # fmt: skip
    assert {name for name in expected if stats[name] < 5} == set()


def test_the_schema_is_the_same_text() -> None:
    assert (ROOT / SCHEMA).read_text(encoding="utf-8") == accepted_file(SCHEMA)
    old, new = (core.modules["definition"].WorkflowDefinition for core in both())
    assert json.dumps(old.model_json_schema()) == json.dumps(new.model_json_schema())


def test_only_additions_to_the_lists() -> None:
    old = both()[0].modules["planning"]
    assert [s.value for s in old.StepState] == [s for s in StepState if s not in NEW_STATES]
    assert set(STATES) == set(StepState) - NEW_STATES
    assert [s.value for s in old.RunState] == list(RunState)
    listed = accepted_file("packages/core/flowforge_core/failures.py")
    assert {code for code in FailureCode if f'"{code}"' not in listed} == NEW_CODES
    assert ACCEPTED in (ROOT / "docs/reviews/phase-2c1-verification.md").read_text("utf-8")


@pytest.mark.parametrize("repeatable", [True, False])
@pytest.mark.parametrize("limit", [1, 2, 3, 100])
@pytest.mark.parametrize("attempt", [1, 2, 3, 4])
def test_the_rule_for_lost_attempts(repeatable: bool, limit: int, attempt: int) -> None:
    """Before, the orchestrator had this rule: unrepeatable, or as many attempts as allowed."""
    before = None if attempt < limit else FinalReason.LOSSES_EXHAUSTED
    if not repeatable:
        before = FinalReason.OUTCOME_UNKNOWN
    kind = "load" if repeatable else "pay"
    plan = planning.plan_execution(workflow(f"a:start b:{kind}", "a>b"), TYPES)
    steps = {
        "a": planning.Step(StepState.SUCCEEDED, 1, frozenset({"main"})),
        "b": planning.Step(StepState.RUNNING, attempt),
    }
    state = planning.Execution(RunState.RUNNING, steps)
    assert planning.decide_loss(plan, state, "b", max_losses=limit) is before
