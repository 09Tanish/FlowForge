"""How a new run continues one that has ended."""

from dataclasses import replace
from typing import Any

import pytest
from core_helpers import SERVICES, workflow, workflow_2

from flowforge_core.failures import FailureCode
from flowforge_core.planning import (
    CancelRun,
    Decision,
    Execution,
    ExecutionPlan,
    StartRun,
    Step,
    StepFailed,
    StepLost,
    StepStarted,
    StepSucceeded,
    apply_event,
    cancel,
    plan_execution,
    recover,
)
from flowforge_core.recovery import RecoveryError, RunRecord, continue_run, steps_in_doubt
from flowforge_core.states import ExecutionError, RunState, StepState

MAIN = frozenset({"main"})
SERVICE_FAILED = FailureCode.SERVICE_FAILED
REFUSED_LOGIN = FailureCode.AUTHENTICATION_FAILED
SIGNS = {
    "p": Step(), "R": Step(StepState.READY), "*": Step(StepState.RUNNING, 1),
    "+": Step(StepState.SUCCEEDED, 1, MAIN), "!": Step(StepState.FAILED, 1),
    "=": Step(StepState.REUSED, 0, MAIN), "-": Step(StepState.SKIPPED),
    "x": Step(StepState.CANCELLED), "X": Step(StepState.CANCELLED, 1),
}  # fmt: skip


def ended(plan: ExecutionPlan, run: RunState, signs: str, **changed: Step) -> RunRecord:
    """One sign for each step by ID."""
    steps = {node: SIGNS[sign] for node, sign in zip(sorted(plan.order), signs, strict=True)}
    return RunRecord("test", 1, {"order": 17}, Execution(run, steps | changed))


def signs(record: RunRecord) -> str:
    names = {step: sign for sign, step in SIGNS.items()}
    return "".join(names[step] for _, step in sorted(record.execution.steps.items()))


def go_on(plan: ExecutionPlan, record: RunRecord, **about: Any) -> RunRecord:
    known: dict[str, Any] = {"failures": {}, "interrupted": set()}
    return continue_run(plan, record, **known | about)


CHAIN = plan_execution(workflow("a:start b:load c:pay d", "a>b", "b>c", "c>d"), SERVICES)
FAILED = ended(CHAIN, RunState.FAILED, "++!x")


@pytest.mark.parametrize("plan", [
    CHAIN,
    plan_execution(workflow_2("a:start b:load c:pay d", "a>b", "b>c", "c>d"), SERVICES),
], ids=["format 1", "format 2"])  # fmt: skip
def test_what_succeeded_is_taken_over_and_the_rest_is_executed(plan: ExecutionPlan) -> None:
    following = go_on(plan, FAILED, failures={"c": REFUSED_LOGIN})
    assert (following.execution.run, signs(following)) == ("pending", "==pp")
    assert (following.workflow_id, following.workflow_version) == ("test", 1)
    assert following.input is FAILED.input
    assert signs(FAILED) == "++!x"  # The history stays as it was.

    execution = following.execution
    decision = apply_event(plan, execution, StartRun())
    assert decision.ready == ("c",)
    events = (
        StepStarted("c", 1), StepSucceeded("c", 1, MAIN),
        StepStarted("d", 1), StepSucceeded("d", 1, MAIN),
    )  # fmt: skip
    for event in events:
        decision = apply_event(plan, decision.execution, event)
    assert decision.execution.run is RunState.SUCCEEDED
    assert decision.execution.steps["b"] == Step(StepState.REUSED, 0, MAIN)


def test_a_reused_step_is_never_executed_again() -> None:
    execution = go_on(CHAIN, FAILED, failures={"c": REFUSED_LOGIN}).execution
    running = apply_event(CHAIN, execution, StartRun()).execution
    for state in (execution, running, cancel(running).execution):
        with pytest.raises(ExecutionError, match="can't change from reused to running"):
            apply_event(CHAIN, state, StepStarted("a", 1))


@pytest.mark.parametrize("before", ["+", "*", "R", "p"])
def test_only_results_of_the_same_run_before_come_before_a_reused_step(before: str) -> None:
    """Otherwise it might have got other inputs."""
    record = ended(CHAIN, RunState.RUNNING, f"{before}=R=")
    with pytest.raises(ExecutionError) as caught:
        recover(CHAIN, record.execution)
    assert (caught.value.code, caught.value.node) == ("inconsistent_state", "b")


def test_attempts_and_retries_begin_anew() -> None:
    plan = plan_execution(workflow_2("a:load_first", retry={"max_retries": 1}), SERVICES)
    record = ended(plan, RunState.FAILED, "!", a=Step(StepState.FAILED, 2, retries=1))
    following = go_on(plan, record, failures={"a": SERVICE_FAILED})
    assert following.execution.steps["a"] == Step()


BRANCHES = plan_execution(
    workflow(
        "s:start a:branch b:load c:load d:optional e:pay",
        "s>a", "a.yes>b", "a.no>c", "c>d", "b>e", "d>e",
    ),
    SERVICES,
)  # fmt: skip


def test_skipped_paths_are_taken_over_even_if_the_new_run_never_starts() -> None:
    """Otherwise a reused step could come after one that was cancelled."""
    chosen = Step(StepState.SUCCEEDED, 1, frozenset({"yes"}))
    first = ended(BRANCHES, RunState.FAILED, "p+--!+", a=chosen)
    second = go_on(BRANCHES, first, failures={"e": REFUSED_LOGIN})
    states = [step.state for _, step in sorted(second.execution.steps.items())]
    assert states == ["reused", "reused", "skipped", "skipped", "pending", "reused"]
    assert recover(BRANCHES, second.execution) == Decision(second.execution)

    never_started = cancel(second.execution).execution
    assert [step.state for _, step in sorted(never_started.steps.items())] == [
        "reused", "reused", "skipped", "skipped", "cancelled", "reused",
    ]  # fmt: skip
    assert recover(BRANCHES, never_started) == Decision(never_started)
    assert go_on(BRANCHES, replace(second, execution=never_started)) == second


def test_a_path_that_was_still_open_is_decided_at_the_start() -> None:
    plan = plan_execution(workflow("s:start a:branch b c:start", "s>a", "a.no>b"), SERVICES)
    chosen = Step(StepState.SUCCEEDED, 1, frozenset({"yes"}))
    record = ended(plan, RunState.FAILED, "+x!+", a=chosen)
    following = go_on(plan, record, failures={"c": REFUSED_LOGIN})
    started = apply_event(plan, following.execution, StartRun()).execution
    assert [step.state for _, step in sorted(started.steps.items())] == [
        "reused", "skipped", "ready", "reused",
    ]  # fmt: skip


@pytest.mark.parametrize("run", [RunState.PENDING, RunState.RUNNING, RunState.SUCCEEDED])
def test_only_a_run_that_failed_or_was_cancelled_can_be_continued(run: RunState) -> None:
    states = {"pending": "pppp", "running": "+*pp", "succeeded": "++++"}
    with pytest.raises(RecoveryError) as caught:
        go_on(CHAIN, ended(CHAIN, run, states[run]))
    assert (caught.value.code, caught.value.nodes) == ("run_not_recoverable", ())


@pytest.mark.parametrize("change", [{"workflow_id": "other"}, {"workflow_version": 2}])
def test_results_of_another_workflow_or_version_are_never_used(change: dict[str, Any]) -> None:
    with pytest.raises(RecoveryError) as caught:
        go_on(CHAIN, replace(FAILED, **change), failures={"c": REFUSED_LOGIN})
    assert caught.value.code == "other_workflow"


def test_a_state_that_contradicts_the_workflow_is_refused() -> None:
    with pytest.raises(ExecutionError) as caught:
        go_on(CHAIN, ended(CHAIN, RunState.FAILED, "+x+!"))
    assert caught.value.code == "inconsistent_state"
    less = Execution(RunState.FAILED, {"a": SIGNS["!"]})
    with pytest.raises(ExecutionError, match="don't match the workflow"):
        go_on(CHAIN, replace(FAILED, execution=less))


# Steps whose effect is uncertain

SEVERAL = plan_execution(workflow("a:load_first b:load_first c:pay_first d:pay_first"), SERVICES)


@pytest.mark.parametrize(
    ("states", "failures", "interrupted", "expected"),
    [
        ("++!+", {"c": SERVICE_FAILED}, "", "c"),
        ("++!+", {"c": FailureCode.OUTCOME_UNKNOWN}, "", "c"),
        ("++!+", {"c": FailureCode.RATE_LIMITED}, "", ""),
        ("++!+", {}, "", "c"),  # Nobody saved why, so nobody knows.
        ("!+++", {"a": SERVICE_FAILED}, "", ""),
        ("!+++", {"a": FailureCode.OUTCOME_UNKNOWN}, "", "a"),
        ("!+Xx", {"a": SERVICE_FAILED}, "", ""),  # c was ready again, and not in progress.
        ("!+XX", {"a": SERVICE_FAILED}, "cd", "cd"),
        ("!X++", {"a": SERVICE_FAILED}, "b", ""),
        ("++!!", {"c": SERVICE_FAILED, "d": FailureCode.TIMEOUT}, "", "cd"),
        ("!+++", {"a": SERVICE_FAILED, "c": SERVICE_FAILED}, "d", ""),  # Those succeeded.
    ],
)
def test_a_person_has_to_confirm_what_could_happen_twice(
    states: str, failures: dict[str, FailureCode], interrupted: str, expected: str
) -> None:
    record = ended(SEVERAL, RunState.FAILED, states)
    about: dict[str, Any] = {"failures": failures, "interrupted": set(interrupted)}
    assert steps_in_doubt(SEVERAL, record.execution, **about) == tuple(expected)
    if expected:
        with pytest.raises(RecoveryError) as caught:
            go_on(SEVERAL, record, **about, confirmed=set(expected[1:]))
        assert caught.value.code == "confirmation_required"
        assert caught.value.nodes == (expected[0],)
    following = go_on(SEVERAL, record, **about, confirmed=set(expected))
    assert signs(following) == "".join("=" if sign == "+" else "p" for sign in states)


@pytest.mark.parametrize("confirmed", [{"a"}, {"b"}, {"nobody"}, {"a", "c"}])
def test_only_steps_in_doubt_can_be_confirmed(confirmed: set[str]) -> None:
    """So that nobody confirms something else by mistake."""
    record = ended(SEVERAL, RunState.FAILED, "+!!+")
    failures = {"b": SERVICE_FAILED, "c": SERVICE_FAILED}
    with pytest.raises(RecoveryError) as caught:
        go_on(SEVERAL, record, failures=failures, confirmed=confirmed)
    assert caught.value.code == "confirmation_not_needed"
    assert caught.value.nodes == tuple(sorted(confirmed - {"c"}))


def test_a_result_that_came_too_late_is_not_reused() -> None:
    """It was never accepted, so nothing was saved that could be taken over."""
    state = Execution(RunState.PENDING, dict.fromkeys(SEVERAL.order, Step()))
    for event in (
        StartRun(), StepStarted("c", 1), CancelRun(), StepSucceeded("c", 1, MAIN), StepLost("c", 1),
    ):  # fmt: skip
        state = apply_event(SEVERAL, state, event).execution
    record = RunRecord("test", 1, None, state)
    with pytest.raises(RecoveryError, match="nobody knows") as caught:
        go_on(SEVERAL, record, interrupted={"c"})
    assert caught.value.nodes == ("c",)


def test_a_chain_of_runs_never_repeats_what_succeeded() -> None:
    record = FAILED
    for _ in range(4):
        following = go_on(CHAIN, record, failures={"c": REFUSED_LOGIN})
        assert signs(following) == "==pp"
        state = apply_event(CHAIN, following.execution, StartRun()).execution
        for event in (StepStarted("c", 1), StepFailed("c", 1)):
            state = apply_event(CHAIN, state, event).execution
        record = replace(following, execution=state)
        assert signs(record) == "==!x"
    assert record.input is FAILED.input
