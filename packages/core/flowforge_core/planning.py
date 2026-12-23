"""Decides what happens next in a run. Nothing here executes, stores or waits.

The rules are explained in docs/architecture/execution-planning.md and failure-semantics.md.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from enum import StrEnum
from heapq import heapify, heappop, heappush
from types import MappingProxyType

from flowforge_core.contracts import NodeRegistry, NodeType
from flowforge_core.definition import Edge, WorkflowDefinition
from flowforge_core.graph import Graph, topological_order
from flowforge_core.issues import InvalidWorkflowError
from flowforge_core.states import (
    ExecutionError,
    ExecutionErrorCode,
    RunState,
    StepState,
    check_run_transition,
    check_step_transition,
)
from flowforge_core.validation import validate_workflow


@dataclass(frozen=True)
class ExecutionPlan:
    """A valid workflow, prepared for quick decisions. Create it with plan_execution()."""

    definition: WorkflowDefinition
    graph: Graph
    order: tuple[str, ...]
    position: Mapping[str, int]
    contracts: Mapping[str, NodeType]
    incoming: Mapping[str, tuple[Edge, ...]]


@dataclass(frozen=True)
class Step:
    state: StepState = StepState.PENDING
    attempt: int = 0  # How often it was started.
    outputs: frozenset[str] = frozenset()  # The output ports it used, once it succeeded.


@dataclass(frozen=True)
class Execution:
    """The state of one run. This and the definition are all that a decision depends on."""

    run: RunState
    steps: Mapping[str, Step]


@dataclass(frozen=True)
class StartRun:
    pass


@dataclass(frozen=True)
class CancelRun:
    pass


@dataclass(frozen=True)
class StepStarted:
    node: str
    attempt: int


@dataclass(frozen=True)
class StepSucceeded:
    node: str
    attempt: int
    outputs: frozenset[str]


@dataclass(frozen=True)
class StepFailed:
    node: str
    attempt: int


@dataclass(frozen=True)
class StepLost:
    """Its worker disappeared, so another one has to start it again."""

    node: str
    attempt: int


StepEvent = StepStarted | StepSucceeded | StepFailed | StepLost
Event = StartRun | CancelRun | StepEvent


class Ignored(StrEnum):
    """Why an event changed nothing. Both are normal when messages are delivered twice."""

    DUPLICATE = "duplicate"  # Exactly this has happened already.
    LATE = "late"  # The attempt or the run it belongs to is over.


@dataclass(frozen=True)
class Transition:
    node: str
    before: StepState
    after: StepState


@dataclass(frozen=True)
class Decision:
    execution: Execution
    transitions: tuple[Transition, ...] = ()  # In order. A step can change twice.
    ignored: Ignored | None = None

    @property
    def ready(self) -> tuple[str, ...]:
        """The steps that may start now because of this decision."""
        return tuple(
            change.node
            for change in self.transitions
            if change.after is StepState.READY
            and self.execution.steps[change.node].state is StepState.READY
        )


@dataclass(frozen=True)
class Progress:
    run: RunState
    steps: Mapping[StepState, tuple[str, ...]]
    blocked: Mapping[str, tuple[str, ...]]  # Each waiting step, and what it still waits for.


def plan_execution(definition: WorkflowDefinition, types: NodeRegistry) -> ExecutionPlan:
    """Prepare a workflow. Raises InvalidWorkflowError if it can't run. O(V + E), plus sorting."""
    result = validate_workflow(definition, types)
    if not result.is_valid:
        raise InvalidWorkflowError(result)
    graph = Graph.build(
        (node.id for node in definition.nodes),
        ((edge.source, edge.target) for edge in definition.edges),
    )
    order = topological_order(graph)
    incoming: dict[str, list[Edge]] = {node: [] for node in order}
    for edge in definition.edges:
        incoming[edge.target].append(edge)
    return ExecutionPlan(
        definition,
        graph,
        order,
        MappingProxyType({node: index for index, node in enumerate(order)}),
        MappingProxyType(
            {node.id: types.versions(node.type)[node.type_version] for node in definition.nodes}
        ),
        MappingProxyType({node: tuple(edges) for node, edges in incoming.items()}),
    )


def initial_execution(plan: ExecutionPlan) -> Execution:
    return Execution(RunState.PENDING, MappingProxyType(dict.fromkeys(plan.order, Step())))


def apply_event(plan: ExecutionPlan, execution: Execution, event: Event) -> Decision:
    """Work out what an event changes.

    Repeated and late events change nothing. Impossible ones raise ExecutionError. Only the steps
    after the changed one are looked at, unless the event ends or starts the run.
    """
    match event:
        case StartRun():
            if execution.run is not RunState.PENDING:
                cancelled = execution.run is RunState.CANCELLED
                return Decision(execution, (), Ignored.LATE if cancelled else Ignored.DUPLICATE)
            changes = _PlannedChanges(plan, execution)
            changes.set_run(RunState.RUNNING)
            changes.release(plan.order)
        case CancelRun():
            return cancel(execution)
        case _:
            ignored = _check_step_event(plan, execution, event)
            if ignored:
                return Decision(execution, (), ignored)
            changes = _PlannedChanges(plan, execution)
            changes.record(event)
    return changes.decide()


def cancel(execution: Execution) -> Decision:
    """What CancelRun changes. It needs no plan, so a run can always be cancelled.

    A plan can't be made if this release no longer knows one of the node types.
    """
    if execution.run.is_terminal:
        cancelled = execution.run is RunState.CANCELLED
        return Decision(execution, (), Ignored.DUPLICATE if cancelled else Ignored.LATE)
    changes = _Changes(execution, tuple(sorted(execution.steps)))
    changes.cancel(StepState.PENDING, StepState.READY, StepState.RUNNING)
    changes.set_run(RunState.CANCELLED)
    return changes.decide()


def recover(plan: ExecutionPlan, execution: Execution) -> Decision:
    """Finish what a crash interrupted, from the saved state alone.

    Raises ExecutionError if the state contradicts the workflow. Calling it again changes nothing.
    """
    _check_consistency(plan, execution)
    changes = _PlannedChanges(plan, execution)
    if execution.run is RunState.RUNNING:
        if changes.has_failure():
            changes.cancel(StepState.PENDING, StepState.READY)
        else:
            changes.release(plan.order)
        changes.finish_if_done()
    return changes.decide()


def active_inputs(
    plan: ExecutionPlan, execution: Execution, node: str
) -> Mapping[str, tuple[Edge, ...]]:
    """Return the connections that supply each input port, in the order of the document.

    A port without any is an optional input that got nothing.
    """
    inputs: dict[str, list[Edge]] = {port.name: [] for port in plan.contracts[node].inputs}
    for edge in plan.incoming[node]:
        if edge.source_port in execution.steps[edge.source].outputs:
            inputs[edge.target_port].append(edge)
    return MappingProxyType({port: tuple(edges) for port, edges in inputs.items()})


def summarize(plan: ExecutionPlan, execution: Execution) -> Progress:
    """Describe a run for people. O(V + E)."""
    steps: dict[StepState, list[str]] = {state: [] for state in StepState}
    blocked = {}
    for node in plan.order:
        state = execution.steps[node].state
        steps[state].append(node)
        if state is StepState.PENDING:
            blocked[node] = tuple(
                before
                for before in plan.graph.predecessors[node]
                if not execution.steps[before].state.is_terminal
            )
    return Progress(
        execution.run,
        MappingProxyType({state: tuple(nodes) for state, nodes in steps.items()}),
        MappingProxyType(blocked),
    )


def _outcome(plan: ExecutionPlan, steps: Mapping[str, Step], node: str) -> StepState:
    """The rule for joins: wait until every step before it has ended, then run or skip."""
    incoming = plan.incoming[node]
    if not incoming:
        return StepState.READY
    active = set()
    # Backwards, because steps usually end in order. This way a wide join is rarely read in full.
    for edge in reversed(incoming):
        source = steps[edge.source]
        if source.state is StepState.SUCCEEDED:
            if edge.source_port in source.outputs:
                active.add(edge.target_port)
        elif source.state is not StepState.SKIPPED:
            return StepState.PENDING
    required = (port.name for port in plan.contracts[node].inputs if port.required)
    return StepState.READY if active and active.issuperset(required) else StepState.SKIPPED


class _Changes:
    """Collects the consequences of one event on a private copy."""

    def __init__(self, execution: Execution, order: tuple[str, ...]) -> None:
        self.run = execution.run
        self.order = order
        steps = execution.steps
        # Every event copies all steps. dict() is about ten times slower for a read-only view.
        self.steps = steps.copy() if isinstance(steps, MappingProxyType) else dict(steps)
        self.transitions: list[Transition] = []

    def set_run(self, state: RunState) -> None:
        check_run_transition(self.run, state)
        self.run = state

    def set_step(self, node: str, step: Step) -> None:
        before = self.steps[node].state
        check_step_transition(node, before, step.state)
        self.steps[node] = step
        self.transitions.append(Transition(node, before, step.state))

    def cancel(self, *states: StepState) -> None:
        for node in self.order:
            if self.steps[node].state in states:
                self.set_step(node, replace(self.steps[node], state=StepState.CANCELLED))

    def decide(self) -> Decision:
        execution = Execution(self.run, MappingProxyType(self.steps))
        return Decision(execution, tuple(self.transitions))


class _PlannedChanges(_Changes):
    """The consequences that depend on the connections between the steps."""

    def __init__(self, plan: ExecutionPlan, execution: Execution) -> None:
        super().__init__(execution, plan.order)
        self.plan = plan

    def record(self, event: StepEvent) -> None:
        node, step = event.node, self.steps[event.node]
        match event:
            case StepStarted():
                self.set_step(node, Step(StepState.RUNNING, event.attempt))
            case StepSucceeded():
                self.set_step(node, replace(step, state=StepState.SUCCEEDED, outputs=event.outputs))
                self.release(self.plan.graph.successors[node])
                self.finish_if_done()
            case StepFailed():
                self.set_step(node, replace(step, state=StepState.FAILED))
                self.cancel(StepState.PENDING, StepState.READY)
                self.finish_if_done()
            case StepLost():
                self.set_step(node, replace(step, state=StepState.READY))
                if self.has_failure():
                    self.cancel(StepState.READY)
                    self.finish_if_done()

    def release(self, nodes: Iterable[str]) -> None:
        """Decide about waiting steps, and about those after each one that is skipped."""
        positions = [self.plan.position[node] for node in nodes]
        heapify(positions)
        while positions:
            node = self.plan.order[heappop(positions)]
            if self.steps[node].state is not StepState.PENDING:
                continue
            state = _outcome(self.plan, self.steps, node)
            if state is not StepState.PENDING:
                self.set_step(node, Step(state))
            if state is StepState.SKIPPED:
                for successor in self.plan.graph.successors[node]:
                    heappush(positions, self.plan.position[successor])

    def has_failure(self) -> bool:
        return any(step.state is StepState.FAILED for step in self.steps.values())

    def finish_if_done(self) -> None:
        # Backwards, because an unfinished step is usually near the end.
        if all(self.steps[node].state.is_terminal for node in reversed(self.plan.order)):
            self.set_run(RunState.FAILED if self.has_failure() else RunState.SUCCEEDED)


def _check_step_event(
    plan: ExecutionPlan, execution: Execution, event: StepEvent
) -> Ignored | None:
    """Return why the event can be ignored, or None if it applies."""
    node = event.node
    step = execution.steps.get(node)
    if step is None:
        message = f"the workflow has no step {node!r}"
        raise ExecutionError(ExecutionErrorCode.UNKNOWN_STEP, message, node)
    if isinstance(event, StepSucceeded):
        unknown = event.outputs - {port.name for port in plan.contracts[node].outputs}
        if unknown:
            message = f"step {node!r} has no output {', '.join(sorted(unknown))}"
            raise ExecutionError(ExecutionErrorCode.UNKNOWN_OUTPUT, message, node)

    is_start = isinstance(event, StepStarted)
    next_attempt = step.attempt + 1 if is_start else step.attempt
    if not 1 <= event.attempt <= next_attempt:
        message = f"step {node!r} never had attempt {event.attempt}"
        raise ExecutionError(ExecutionErrorCode.UNKNOWN_ATTEMPT, message, node)
    if event.attempt < step.attempt:
        return Ignored.LATE
    # A new attempt applies if the step is ready, which the transition checks.
    if event.attempt > step.attempt or (step.state is StepState.RUNNING and not is_start):
        return None
    match event, step.state:
        case (StepStarted(), StepState.RUNNING):
            return Ignored.DUPLICATE
        case (StepSucceeded(), StepState.SUCCEEDED) if event.outputs == step.outputs:
            return Ignored.DUPLICATE
        case (StepFailed(), StepState.FAILED) | (StepLost(), StepState.READY):
            return Ignored.DUPLICATE
        case (StepSucceeded() | StepFailed(), StepState.SUCCEEDED | StepState.FAILED):
            message = f"attempt {event.attempt} of step {node!r} already ended differently"
            raise ExecutionError(ExecutionErrorCode.CONFLICTING_RESULT, message, node)
    return Ignored.LATE


def _check_consistency(plan: ExecutionPlan, execution: Execution) -> None:
    def refuse(message: str, node: str | None = None) -> None:
        raise ExecutionError(ExecutionErrorCode.INCONSISTENT_STATE, message, node)

    steps, run = execution.steps, execution.run
    if steps.keys() != plan.position.keys():
        refuse("the saved steps don't match the workflow")
    if run.is_terminal and any(not step.state.is_terminal for step in steps.values()):
        refuse("the run has ended, but some of its steps haven't")
    ended_early = run is RunState.CANCELLED or any(
        step.state is StepState.FAILED for step in steps.values()
    )
    if (run is RunState.SUCCEEDED and ended_early) or (run is RunState.FAILED and not ended_early):
        refuse("the result of the run doesn't match its steps")

    for node in plan.order:
        step = steps[node]
        started = step.state in (StepState.RUNNING, StepState.SUCCEEDED, StepState.FAILED)
        if step.state is StepState.PENDING:
            possible = step.attempt == 0
        elif run is RunState.PENDING:
            possible = False
        elif step.state is StepState.CANCELLED:
            possible = ended_early
        elif step.state is StepState.SKIPPED:
            possible = step.attempt == 0 and _outcome(plan, steps, node) is StepState.SKIPPED
        else:
            possible = _outcome(plan, steps, node) is StepState.READY
        if started and step.attempt < 1:
            possible = False
        outputs = {port.name for port in plan.contracts[node].outputs}
        if step.outputs and (step.state is not StepState.SUCCEEDED or step.outputs - outputs):
            possible = False
        if not possible:
            refuse(f"step {node!r} can't be {step.state} here", node)
