"""How a new run continues one that has failed or was cancelled.

A run that has ended never changes again. The new one takes over what succeeded, and executes the
rest. docs/architecture/dead-letter-management.md explains the rules.
"""

from collections.abc import Iterable, Mapping, Set
from dataclasses import dataclass, replace
from enum import StrEnum
from types import MappingProxyType
from typing import Any

from flowforge_core.failures import FailureCode, is_effect_unknown
from flowforge_core.planning import SUCCESSFUL, Execution, ExecutionPlan, Step, recover
from flowforge_core.states import RunState, StepState


@dataclass(frozen=True)
class RunRecord:
    """What a run was started with, and its state."""

    workflow_id: str
    workflow_version: int
    input: Any
    execution: Execution


class RecoveryErrorCode(StrEnum):
    NOT_RECOVERABLE = "run_not_recoverable"  # It succeeded, or hasn't ended.
    OTHER_WORKFLOW = "other_workflow"  # The plan belongs to another workflow or version.
    CONFIRMATION_REQUIRED = "confirmation_required"
    CONFIRMATION_NOT_NEEDED = "confirmation_not_needed"  # Or there is no such step.


class RecoveryError(Exception):
    def __init__(self, code: RecoveryErrorCode, message: str, nodes: Iterable[str] = ()) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.nodes = tuple(nodes)


def steps_in_doubt(
    plan: ExecutionPlan,
    execution: Execution,
    *,
    failures: Mapping[str, FailureCode],
    interrupted: Set[str],
) -> tuple[str, ...]:
    """The unfinished steps that may have had an effect that must not happen twice.

    Failures are the codes of the failed steps. Interrupted are the steps that were in progress
    when the run was cancelled or its deadline passed: nobody was told how they ended.
    """

    def in_doubt(node: str) -> bool:
        repeatable = plan.contracts[node].repeatable
        if execution.steps[node].state is StepState.FAILED:
            code = failures.get(node, FailureCode.OUTCOME_UNKNOWN)
            return is_effect_unknown(code, repeatable=repeatable)
        is_cancelled = execution.steps[node].state is StepState.CANCELLED
        return is_cancelled and node in interrupted and not repeatable

    return tuple(node for node in plan.order if in_doubt(node))


def continue_run(
    plan: ExecutionPlan,
    ended: RunRecord,
    *,
    failures: Mapping[str, FailureCode],
    interrupted: Set[str],
    confirmed: Set[str] = frozenset(),
) -> RunRecord:
    """The new run, before its start. It has the same version and input as the one that ended.

    Confirmed are the steps in doubt that a person wants to execute again. Whoever saves the new
    run has to make sure that each run is continued only once. Raises RecoveryError, and
    ExecutionError if the saved state contradicts the workflow.
    """
    definition, execution = plan.definition, ended.execution
    if (ended.workflow_id, ended.workflow_version) != (definition.id, definition.version):
        message = "the results belong to another workflow or version"
        raise RecoveryError(RecoveryErrorCode.OTHER_WORKFLOW, message)
    if execution.run not in (RunState.FAILED, RunState.CANCELLED):
        message = f"a run that is {execution.run} can't be continued"
        raise RecoveryError(RecoveryErrorCode.NOT_RECOVERABLE, message)
    recover(plan, execution)  # Of a run that has ended, it only checks the state.

    doubtful = steps_in_doubt(plan, execution, failures=failures, interrupted=interrupted)
    if not_needed := sorted(confirmed - set(doubtful)):
        message = "these steps don't exist or need no confirmation"
        raise RecoveryError(RecoveryErrorCode.CONFIRMATION_NOT_NEEDED, message, not_needed)
    if missing := [node for node in doubtful if node not in confirmed]:
        message = "nobody knows whether these steps had their effect"
        raise RecoveryError(RecoveryErrorCode.CONFIRMATION_REQUIRED, message, missing)

    steps = MappingProxyType({node: _taken_over(execution.steps[node]) for node in plan.order})
    return replace(ended, execution=Execution(RunState.PENDING, steps))


def _taken_over(step: Step) -> Step:
    if step.state in SUCCESSFUL:
        return Step(StepState.REUSED, outputs=step.outputs)
    # Decided now, so that the new run has no gap before a reused step, even if it never starts.
    return Step(StepState.SKIPPED if step.state is StepState.SKIPPED else StepState.PENDING)
