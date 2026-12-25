import pytest

from flowforge_core.states import (
    RUN_TRANSITIONS,
    STEP_TRANSITIONS,
    ExecutionError,
    ExecutionErrorCode,
    RunState,
    StepState,
    check_run_transition,
    check_step_transition,
)

# Written out a second time on purpose: a change of the rules has to be made twice.
RUN = """
pending running
pending cancelled
running succeeded
running failed
running cancelled
"""
STEP = """
pending ready
pending skipped
pending cancelled
ready running
ready cancelled
running succeeded
running waiting
running failed
running ready
running cancelled
waiting ready
waiting cancelled
"""


@pytest.mark.parametrize("before", RunState)
@pytest.mark.parametrize("after", RunState)
def test_run_transitions(before: RunState, after: RunState) -> None:
    if f"{before} {after}" in RUN.splitlines():
        check_run_transition(before, after)
    else:
        with pytest.raises(ExecutionError) as caught:
            check_run_transition(before, after)
        assert caught.value.code is ExecutionErrorCode.ILLEGAL_TRANSITION


@pytest.mark.parametrize("before", StepState)
@pytest.mark.parametrize("after", StepState)
def test_step_transitions(before: StepState, after: StepState) -> None:
    if f"{before} {after}" in STEP.splitlines():
        check_step_transition("a", before, after)
    else:
        with pytest.raises(ExecutionError) as caught:
            check_step_transition("a", before, after)
        assert (caught.value.code, caught.value.node) == (
            ExecutionErrorCode.ILLEGAL_TRANSITION,
            "a",
        )


def test_terminal_states() -> None:
    assert {s for s in RunState if s.is_terminal} == {"succeeded", "failed", "cancelled"}
    assert {s for s in StepState if s.is_terminal} == {
        "succeeded",
        "failed",
        "reused",
        "skipped",
        "cancelled",
    }
    assert RUN_TRANSITIONS.keys() == set(RunState)
    assert STEP_TRANSITIONS.keys() == set(StepState)
