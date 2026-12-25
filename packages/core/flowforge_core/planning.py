"""Decides what happens next in a run. Nothing here executes, stores or waits.

The rules are explained in docs/architecture/execution-planning.md, failure-semantics.md and
retry-state-machine.md. Who needs the time or a random number has to pass it.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import StrEnum
from heapq import heapify, heappop, heappush
from types import MappingProxyType

from flowforge_core.contracts import NodeRegistry, NodeType
from flowforge_core.definition import AnyDefinition, Edge, WorkflowDefinitionV2, to_latest
from flowforge_core.failures import FailureCode
from flowforge_core.graph import Graph, topological_order
from flowforge_core.issues import InvalidWorkflowError
from flowforge_core.retries import (
    FinalReason,
    Retry,
    RetryPolicy,
    next_retry,
    why_not_again_after_loss,
    why_not_retryable,
)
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

    definition: WorkflowDefinitionV2  # In the latest format, whatever it was saved in.
    graph: Graph
    order: tuple[str, ...]
    position: Mapping[str, int]
    contracts: Mapping[str, NodeType]
    incoming: Mapping[str, tuple[Edge, ...]]
    policies: Mapping[str, RetryPolicy]  # Only of the nodes that have one.


@dataclass(frozen=True)
class Step:
    state: StepState = StepState.PENDING
    attempt: int = 0  # How often it was started.
    outputs: frozenset[str] = frozenset()  # The output ports it used, once it succeeded.
    retries: int = 0  # How many failures were followed by another attempt. Never reset.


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
class RunExpired:
    """Its deadline has passed."""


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
    """For good: there is no further attempt."""

    node: str
    attempt: int


@dataclass(frozen=True)
class StepRetryScheduled:
    """It failed, and is tried again at a time that the caller saves."""

    node: str
    attempt: int


@dataclass(frozen=True)
class StepRetryDue:
    """The time of its next attempt has come."""

    node: str
    attempt: int  # The one that failed.


@dataclass(frozen=True)
class StepLost:
    """Its worker disappeared, so another one has to start it again."""

    node: str
    attempt: int


StepEvent = StepStarted | StepSucceeded | StepFailed | StepRetryScheduled | StepRetryDue | StepLost
Event = StartRun | CancelRun | RunExpired | StepEvent

# The state of the step after each event, unless the end of the run changes it too.
LEADS_TO: Mapping[type[StepEvent], StepState] = MappingProxyType(
    {
        StepStarted: StepState.RUNNING,
        StepSucceeded: StepState.SUCCEEDED,
        StepFailed: StepState.FAILED,
        StepRetryScheduled: StepState.WAITING,
        StepRetryDue: StepState.READY,
        StepLost: StepState.READY,
    }
)


# What a failure for good or the end of the run cancels at once.
NOT_STARTED = (StepState.PENDING, StepState.READY, StepState.WAITING)
SUCCESSFUL = (StepState.SUCCEEDED, StepState.REUSED)  # Its outputs count.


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
    blocked: Mapping[str, tuple[str, ...]]  # Each pending step, and what it still waits for.


def plan_execution(definition: AnyDefinition, types: NodeRegistry) -> ExecutionPlan:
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
    latest = to_latest(definition)
    return ExecutionPlan(
        latest,
        graph,
        order,
        MappingProxyType({node: index for index, node in enumerate(order)}),
        MappingProxyType(
            {node.id: types.versions(node.type)[node.type_version] for node in definition.nodes}
        ),
        MappingProxyType({node: tuple(edges) for node, edges in incoming.items()}),
        MappingProxyType({node.id: node.retry for node in latest.nodes if node.retry}),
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
        case RunExpired():
            return _expire(execution)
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
    return _end_now(execution, RunState.CANCELLED)


def deadline_of(plan: ExecutionPlan, started_at: datetime) -> datetime | None:
    """Until when a run has to end. It counts from the start of the run, not from its creation."""
    seconds = plan.definition.limits.deadline_seconds
    return None if seconds is None else started_at + timedelta(seconds=seconds)


def expire(execution: Execution, deadline: datetime | None, now: datetime) -> Decision:
    """End a run whose deadline has come. Before that moment, nothing changes. It needs no plan."""
    return _expire(execution) if is_over(deadline, now) else Decision(execution)


def wake(
    execution: Execution,
    retry_at: Mapping[str, datetime],
    now: datetime,
    deadline: datetime | None = None,
) -> Decision:
    """Make the waiting steps ready whose time has come, all together. It needs no plan.

    Steps that no longer wait are left out, so calling it twice does no harm. Nothing is woken in a
    run whose deadline has come, even if nobody has ended it yet.
    """
    changes = _Changes(execution, ())
    for node, moment in retry_at.items() if not is_over(deadline, now) else ():
        step = execution.steps[node]
        if step.state is StepState.WAITING and has_come(moment, now):
            changes.set_step(node, replace(step, state=StepState.READY))
    return changes.decide()


def has_come(moment: datetime, now: datetime) -> bool:
    """The rule for every saved time: from that moment on, and not a microsecond before."""
    return moment <= now


def is_over(deadline: datetime | None, moment: datetime) -> bool:
    """Whether a run has no time left at a moment. An attempt planned for then never starts."""
    return deadline is not None and has_come(deadline, moment)


def is_parked(execution: Execution) -> bool:
    """Whether a run can only wait: a retry is planned, and nothing is ready or in progress."""
    states = {step.state for step in execution.steps.values()}
    return StepState.WAITING in states and states.isdisjoint((StepState.READY, StepState.RUNNING))


def decide_failure(  # noqa: PLR0913 - the code, and what only the caller can know
    plan: ExecutionPlan,
    execution: Execution,
    node: str,
    code: FailureCode,
    *,
    elapsed: float,
    chance: float,
    not_before: float = 0,
) -> Retry | FinalReason:
    """Decide what follows when a running step reports a failure.

    After a Retry comes StepRetryScheduled, and after a reason StepFailed. Elapsed are the seconds
    since the first attempt of the step began, and the chance is a random number from 0 to 1.
    """
    policy = plan.policies.get(node)
    reason = why_not_retryable(policy, code, repeatable=plan.contracts[node].repeatable)
    if reason or not policy:
        return reason or FinalReason.NOT_IN_POLICY
    if _has_failure(execution.steps):
        return FinalReason.RUN_ALREADY_FAILED
    retries = execution.steps[node].retries
    return next_retry(
        policy, retries=retries, elapsed=elapsed, chance=chance, not_before=not_before
    )


def decide_loss(
    plan: ExecutionPlan, execution: Execution, node: str, *, max_losses: int
) -> FinalReason | None:
    """Decide what follows when a running step was lost. None: StepLost. A reason: StepFailed."""
    step = execution.steps[node]
    return why_not_again_after_loss(
        attempt=step.attempt,
        retries=step.retries,
        repeatable=plan.contracts[node].repeatable,
        max_losses=max_losses,
    )


@dataclass(frozen=True)
class AttemptCounts:
    """What became of the attempts of a step. Everything follows from two saved numbers."""

    starts: int
    retries: int
    failures: int  # That were reported.
    lost: int
    recovery_starts: int  # Allowed after a lost attempt.


def count_attempts(
    step: Step, *, given_up: bool = False, interrupted: bool = False
) -> AttemptCounts:
    """Tell lost attempts from reported failures.

    Two things can't be seen from the numbers: whether a failed step was given up because it lost
    its last attempt, and whether a cancelled step was in progress.
    """
    has_failed = step.state is StepState.FAILED
    if (given_up and not has_failed) or (interrupted and step.state is not StepState.CANCELLED):
        raise ValueError("only a failed step was given up, and only a cancelled one interrupted")
    # One attempt may be in progress, or have ended in another way than by a loss or a retry.
    in_progress = step.state in (StepState.RUNNING, StepState.SUCCEEDED) or interrupted
    other = in_progress or (has_failed and not given_up)
    lost = step.attempt - step.retries - other
    return AttemptCounts(
        starts=step.attempt,
        retries=step.retries,
        failures=step.retries + (has_failed and not given_up),
        lost=lost,
        recovery_starts=lost - given_up,
    )


def recover(plan: ExecutionPlan, execution: Execution) -> Decision:
    """Finish what a crash interrupted, from the saved state alone.

    Raises ExecutionError if the state contradicts the workflow. Calling it again changes nothing.
    """
    _check_consistency(plan, execution)
    changes = _PlannedChanges(plan, execution)
    if execution.run is RunState.RUNNING:
        if _has_failure(changes.steps):
            changes.cancel(*NOT_STARTED)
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
        if source.state in SUCCESSFUL:
            if edge.source_port in source.outputs:
                active.add(edge.target_port)
        elif source.state is not StepState.SKIPPED:
            return StepState.PENDING
    required = (port.name for port in plan.contracts[node].inputs if port.required)
    return StepState.READY if active and active.issuperset(required) else StepState.SKIPPED


def _has_failure(steps: Mapping[str, Step]) -> bool:
    return any(step.state is StepState.FAILED for step in steps.values())


def _expire(execution: Execution) -> Decision:
    if execution.run is not RunState.RUNNING:
        return Decision(execution, (), Ignored.LATE)
    return _end_now(execution, RunState.FAILED)


def _end_now(execution: Execution, state: RunState) -> Decision:
    changes = _Changes(execution, tuple(sorted(execution.steps)))
    changes.cancel(*NOT_STARTED, StepState.RUNNING)
    changes.set_run(state)
    return changes.decide()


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
                self.set_step(node, Step(StepState.RUNNING, event.attempt, retries=step.retries))
            case StepSucceeded():
                self.set_step(node, replace(step, state=StepState.SUCCEEDED, outputs=event.outputs))
                self.release(self.plan.graph.successors[node])
                self.finish_if_done()
            case StepFailed():
                self.set_step(node, replace(step, state=StepState.FAILED))
                self.cancel(*NOT_STARTED)
                self.finish_if_done()
            case StepRetryScheduled():
                self.check_retry(node, step)
                waiting = replace(step, state=StepState.WAITING, retries=step.retries + 1)
                self.set_step(node, waiting)
            case StepRetryDue():
                self.set_step(node, replace(step, state=StepState.READY))
            case StepLost():
                self.set_step(node, replace(step, state=StepState.READY))
                if _has_failure(self.steps):
                    self.cancel(StepState.READY)
                    self.finish_if_done()

    def release(self, nodes: Iterable[str]) -> None:
        """Decide about pending steps, and about those after each one that is skipped."""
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

    def check_retry(self, node: str, step: Step) -> None:
        """No caller can go beyond the policy, whatever it decided before."""
        policy = self.plan.policies.get(node)
        if not policy or step.retries >= policy.max_retries:
            message = f"step {node!r} has no retry left"
        elif _has_failure(self.steps):
            message = f"step {node!r} can't be tried again, because the run has failed"
        else:
            return
        raise ExecutionError(ExecutionErrorCode.ILLEGAL_TRANSITION, message, node)

    def finish_if_done(self) -> None:
        # Backwards, because an unfinished step is usually near the end.
        if all(self.steps[node].state.is_terminal for node in reversed(self.plan.order)):
            self.set_run(RunState.FAILED if _has_failure(self.steps) else RunState.SUCCEEDED)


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
    affected = StepState.WAITING if isinstance(event, StepRetryDue) else StepState.RUNNING
    if event.attempt > step.attempt or (step.state is affected and not is_start):
        return None
    same_outputs = not isinstance(event, StepSucceeded) or event.outputs == step.outputs
    if step.state is LEADS_TO[type(event)] and same_outputs:
        return Ignored.DUPLICATE
    ended = step.state in (StepState.SUCCEEDED, StepState.FAILED, StepState.WAITING)
    if ended and isinstance(event, StepSucceeded | StepFailed | StepRetryScheduled):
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
    expired = (
        run is RunState.FAILED
        and plan.definition.limits.deadline_seconds is not None
        and any(step.state is StepState.CANCELLED for step in steps.values())
    )
    ended_early = run is RunState.CANCELLED or expired or _has_failure(steps)
    if (run is RunState.SUCCEEDED and ended_early) or (run is RunState.FAILED and not ended_early):
        refuse("the result of the run doesn't match its steps")

    for node in plan.order:
        if not _is_possible(plan, execution, node, ended_early=ended_early):
            refuse(f"step {node!r} can't be {steps[node].state} here", node)


def _is_possible(
    plan: ExecutionPlan, execution: Execution, node: str, *, ended_early: bool
) -> bool:
    steps, step = execution.steps, execution.steps[node]
    outputs = {port.name for port in plan.contracts[node].outputs}
    if step.outputs and (step.state not in SUCCESSFUL or step.outputs - outputs):
        return False
    if step.retries or step.state is StepState.WAITING:
        # Each retry followed an attempt, and none goes beyond the policy.
        policy = plan.policies.get(node)
        if not policy or not 0 < step.retries <= min(policy.max_retries, step.attempt):
            return False
    match step.state:
        case StepState.PENDING:
            return step.attempt == 0
        case StepState.SKIPPED:
            return step.attempt == 0 and _outcome(plan, steps, node) is StepState.SKIPPED
        case StepState.REUSED:
            # Everything before it was taken over from the same run.
            before = {steps[edge.source].state for edge in plan.incoming[node]}
            possible = step.attempt == 0 and before <= {StepState.REUSED, StepState.SKIPPED}
        case StepState.CANCELLED:
            return ended_early and execution.run is not RunState.PENDING
        case StepState.READY | StepState.WAITING:
            possible = execution.run is not RunState.PENDING
        case _:
            possible = execution.run is not RunState.PENDING and step.attempt > step.retries
    return possible and _outcome(plan, steps, node) is StepState.READY
