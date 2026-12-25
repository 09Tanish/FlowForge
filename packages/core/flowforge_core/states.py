"""The states of runs and steps, and which changes are legal."""

from collections.abc import Mapping
from enum import StrEnum
from types import MappingProxyType


class RunState(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"

    @property
    def is_terminal(self) -> bool:
        return not RUN_TRANSITIONS[self]


class StepState(StrEnum):
    PENDING = "pending"  # Something before it hasn't ended.
    READY = "ready"  # A worker may start it.
    RUNNING = "running"
    WAITING = "waiting"  # It failed, and is tried again when the saved time has come.
    SUCCEEDED = "succeeded"
    FAILED = "failed"  # For good: there is no further attempt.
    REUSED = "reused"  # It succeeded in the run that this one continues.
    SKIPPED = "skipped"  # No active path supplied its inputs. That isn't an error.
    CANCELLED = "cancelled"  # The run ended before it could finish.

    @property
    def is_terminal(self) -> bool:
        return not STEP_TRANSITIONS[self]


RUN_TRANSITIONS: Mapping[RunState, frozenset[RunState]] = MappingProxyType(
    {
        RunState.PENDING: frozenset({RunState.RUNNING, RunState.CANCELLED}),
        RunState.RUNNING: frozenset({RunState.SUCCEEDED, RunState.FAILED, RunState.CANCELLED}),
        RunState.SUCCEEDED: frozenset(),
        RunState.FAILED: frozenset(),
        RunState.CANCELLED: frozenset(),
    }
)

STEP_TRANSITIONS: Mapping[StepState, frozenset[StepState]] = MappingProxyType(
    {
        StepState.PENDING: frozenset({StepState.READY, StepState.SKIPPED, StepState.CANCELLED}),
        StepState.READY: frozenset({StepState.RUNNING, StepState.CANCELLED}),
        # Back to READY when its worker disappeared.
        StepState.RUNNING: frozenset(
            {
                StepState.SUCCEEDED,
                StepState.WAITING,
                StepState.FAILED,
                StepState.READY,
                StepState.CANCELLED,
            }
        ),
        StepState.WAITING: frozenset({StepState.READY, StepState.CANCELLED}),
        StepState.SUCCEEDED: frozenset(),
        StepState.FAILED: frozenset(),
        StepState.REUSED: frozenset(),
        StepState.SKIPPED: frozenset(),
        StepState.CANCELLED: frozenset(),
    }
)


class ExecutionErrorCode(StrEnum):
    ILLEGAL_TRANSITION = "illegal_transition"
    UNKNOWN_STEP = "unknown_step"
    UNKNOWN_OUTPUT = "unknown_output"
    UNKNOWN_ATTEMPT = "unknown_attempt"
    CONFLICTING_RESULT = "conflicting_result"
    INCONSISTENT_STATE = "inconsistent_state"


class ExecutionError(ValueError):
    """An event or a saved state that can't be right. Nothing was changed."""

    def __init__(self, code: ExecutionErrorCode, message: str, node: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.node = node


def check_run_transition(before: RunState, after: RunState) -> None:
    if after not in RUN_TRANSITIONS[before]:
        message = f"a run can't change from {before} to {after}"
        raise ExecutionError(ExecutionErrorCode.ILLEGAL_TRANSITION, message)


def check_step_transition(node: str, before: StepState, after: StepState) -> None:
    if after not in STEP_TRANSITIONS[before]:
        message = f"step {node!r} can't change from {before} to {after}"
        raise ExecutionError(ExecutionErrorCode.ILLEGAL_TRANSITION, message, node)
