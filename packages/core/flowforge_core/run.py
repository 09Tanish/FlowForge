"""States of runs and steps, and the rules for what happens next."""

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum

from pydantic import JsonValue

from flowforge_core.definition import Edge, WorkflowDefinition
from flowforge_core.graph import execution_order


class RunState(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class StepState(StrEnum):
    PENDING = "pending"  # Waits for earlier steps.
    READY = "ready"  # A worker may claim it.
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    SKIPPED = "skipped"  # No path that was taken leads here.
    CANCELLED = "cancelled"  # The run ended before this step could.


# Every allowed change. A state that leads nowhere is final.
RUN_TRANSITIONS: Mapping[RunState, frozenset[RunState]] = {
    RunState.PENDING: frozenset({RunState.RUNNING, RunState.CANCELLED}),
    RunState.RUNNING: frozenset({RunState.SUCCEEDED, RunState.FAILED, RunState.CANCELLED}),
    RunState.SUCCEEDED: frozenset(),
    RunState.FAILED: frozenset(),
    RunState.CANCELLED: frozenset(),
}
STEP_TRANSITIONS: Mapping[StepState, frozenset[StepState]] = {
    StepState.PENDING: frozenset({StepState.READY, StepState.SKIPPED, StepState.CANCELLED}),
    StepState.READY: frozenset({StepState.RUNNING, StepState.CANCELLED}),
    # Back to ready when its worker disappears.
    StepState.RUNNING: frozenset(
        {StepState.SUCCEEDED, StepState.FAILED, StepState.READY, StepState.CANCELLED}
    ),
    StepState.SUCCEEDED: frozenset(),
    StepState.FAILED: frozenset(),
    StepState.SKIPPED: frozenset(),
    StepState.CANCELLED: frozenset(),
}


@dataclass(frozen=True)
class Step:
    state: StepState
    outputs: Mapping[str, JsonValue] | None = None  # By port. A port that is missing wasn't used.


@dataclass(frozen=True)
class Decision:
    run: RunState
    changes: Mapping[str, StepState]  # Only the steps that change.


def _incoming(definition: WorkflowDefinition) -> Mapping[str, list[Edge]]:
    incoming: dict[str, list[Edge]] = defaultdict(list)
    for edge in definition.edges:
        incoming[edge.target].append(edge)
    return incoming


def _is_taken(edge: Edge, source: Step) -> bool:
    return source.state is StepState.SUCCEEDED and edge.source_port in (source.outputs or {})


def decide(definition: WorkflowDefinition, steps: Mapping[str, Step]) -> Decision:
    """Say what follows from the current steps. Needs a published workflow and all of its steps.

    A step waits until every node before it has ended. It then runs if at least one connection to
    it was taken, and is skipped otherwise. A failed step ends the run: steps that haven't started
    are cancelled, and steps that are running may finish first.
    """
    states = {node: step.state for node, step in steps.items()}
    if StepState.FAILED in states.values():
        for node, state in states.items():
            if state in (StepState.PENDING, StepState.READY):
                states[node] = StepState.CANCELLED
    else:
        incoming = _incoming(definition)
        for node in execution_order(definition):  # In this order, one pass settles every skip.
            if states[node] is not StepState.PENDING:
                continue
            edges = incoming[node]
            if any(STEP_TRANSITIONS[states[edge.source]] for edge in edges):
                continue
            taken = any(_is_taken(edge, steps[edge.source]) for edge in edges)
            states[node] = StepState.READY if taken or not edges else StepState.SKIPPED

    if any(STEP_TRANSITIONS[state] for state in states.values()):
        run = RunState.RUNNING
    elif StepState.FAILED in states.values():
        run = RunState.FAILED
    elif StepState.CANCELLED in states.values():
        run = RunState.CANCELLED
    else:
        run = RunState.SUCCEEDED
    return Decision(run, {n: state for n, state in states.items() if state != steps[n].state})


def gather_inputs(
    definition: WorkflowDefinition, steps: Mapping[str, Step], node: str
) -> dict[str, list[JsonValue]]:
    """Collect what earlier steps sent to a node, by input port and in the order of the edges."""
    inputs: dict[str, list[JsonValue]] = defaultdict(list)
    for edge in _incoming(definition)[node]:
        source = steps[edge.source]
        if source.outputs is not None and _is_taken(edge, source):
            inputs[edge.target_port].append(source.outputs[edge.source_port])
    return dict(inputs)
