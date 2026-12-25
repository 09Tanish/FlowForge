"""Saves and loads the state of runs. Every rule comes from flowforge_core.planning.

The caller owns the transaction, so what one event changes is saved together or not at all.
"""

from collections import defaultdict
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from types import MappingProxyType
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    ARRAY,
    ColumnElement,
    Insert,
    Text,
    Update,
    func,
    insert,
    literal,
    select,
    text,
    update,
)
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.ext.asyncio import AsyncSession

from flowforge_core.failures import FailureCode
from flowforge_core.planning import (
    CancelRun,
    Decision,
    Execution,
    ExecutionPlan,
    StartRun,
    StepFailed,
    StepLost,
    StepStarted,
    StepSucceeded,
    apply_event,
    cancel,
    initial_execution,
    recover,
)
from flowforge_core.planning import Step as StepStatus
from flowforge_core.states import RunState, StepState
from flowforge_shared.tables import Run, RunEvent, Step, StepAttempt, StepOutput

# What the tables can store. The core has more events for retries and deadlines, which only
# format 2 has. They need a migration first.
Event = StartRun | CancelRun | StepStarted | StepSucceeded | StepFailed | StepLost

_EVENT_TYPES: Mapping[type[Event], str] = {
    StartRun: "run_started",
    CancelRun: "run_cancelled",
    StepStarted: "step_started",
    StepSucceeded: "step_succeeded",
    StepFailed: "step_failed",
    StepLost: "step_lost",
}
_OUTCOMES: Mapping[type[Event], str] = {
    StepSucceeded: "succeeded",
    StepFailed: "failed",
    StepLost: "lost",
}


# With more than these, loading the whole state is about as quick.
MAX_MISSED_EVENTS = 100
_SINCE = text("""
    SELECT sequence, type, node_id, attempt, ARRAY(
        SELECT port FROM step_outputs
        WHERE type = 'step_succeeded' AND run_id = :run_id AND node_id = run_events.node_id
    ) AS ports
    FROM run_events WHERE run_id = :run_id AND sequence >= :known
    ORDER BY sequence LIMIT :limit
""")


class RunNotFoundError(LookupError):
    pass


@dataclass(frozen=True)
class SavedRun:
    """The state of a run as it was after an event."""

    id: UUID
    sequence: int
    execution: Execution


Remembered = Callable[[UUID], SavedRun | None]


@dataclass(frozen=True)
class Failure:
    """Why an attempt failed, for people. Never put data or the text of an exception in it."""

    code: FailureCode
    message: str
    reference: UUID | None = None


@dataclass(frozen=True)
class Lease:
    owner: UUID
    seconds: float


LEASE_LOST = Failure(FailureCode.LEASE_LOST, "The worker was lost before this attempt ended.")


async def create_run(
    session: AsyncSession, plan: ExecutionPlan, *, run_input: Mapping[str, Any], key: str
) -> UUID | None:
    """Create a pending run with all of its steps. None: a run with this key exists already."""
    definition = plan.definition
    execution = initial_execution(plan)
    run_id: UUID | None = await session.scalar(
        postgres_insert(Run)
        .values(
            id=uuid4(),
            workflow_id=UUID(definition.id),
            workflow_version=definition.version,
            state=execution.run,
            input=run_input,
            idempotency_key=key,
        )
        # Waits for a simultaneous request with the same key, then does nothing.
        .on_conflict_do_nothing(index_elements=[Run.workflow_id, Run.idempotency_key])
        .returning(Run.id)
    )
    if run_id is None:
        return None
    # One statement for all steps, because there can be ten thousand.
    nodes = func.unnest(literal(list(execution.steps), ARRAY(Text)))
    rows = select(literal(run_id), nodes, literal(StepState.PENDING.value))
    await session.execute(insert(Step).from_select(["run_id", "node_id", "state"], rows))
    await session.execute(_new_event(run_id, 1, "run_created"))
    return run_id


async def load_execution(session: AsyncSession, run_id: UUID) -> Execution:
    """Load what the core needs to decide. The data of the steps isn't read."""
    run = await session.scalar(select(Run.state).where(Run.id == run_id))
    if run is None:
        raise RunNotFoundError
    ports: dict[str, set[str]] = defaultdict(set)
    outputs = select(StepOutput.node_id, StepOutput.port).where(StepOutput.run_id == run_id)
    for node, port in await session.execute(outputs):
        ports[node].add(port)
    steps = select(Step.node_id, Step.state, Step.attempt).where(Step.run_id == run_id)
    loaded = {
        node: StepStatus(StepState(state), attempt, frozenset(ports[node]))
        for node, state, attempt in await session.execute(steps)
    }
    return Execution(RunState(run), MappingProxyType(loaded))


async def lock_run(
    session: AsyncSession,
    run_id: UUID,
    remembered: Remembered | None = None,
    plan: ExecutionPlan | None = None,
) -> SavedRun:
    """Lock a run until the transaction ends, so that its events are decided one after another."""
    locked = await session.scalar(select(Run.id).where(Run.id == run_id).with_for_update())
    if locked is None:
        raise RunNotFoundError
    return await load_locked_run(session, run_id, remembered, plan)


async def load_locked_run(
    session: AsyncSession,
    run_id: UUID,
    remembered: Remembered | None = None,
    plan: ExecutionPlan | None = None,
) -> SavedRun:
    """Load the state of a run that this transaction has locked.

    Every change of the state adds an event. So a remembered state only needs the events after it,
    which the core applies again. Usually there are none, or a few from other processes. The caller
    may have waited for the lock while another step changed the run, so what it remembers is asked
    for only now.
    """
    if remembered and (known := remembered(run_id)):
        current = await _catch_up(session, known, plan)
        if current:
            return current
    # Its own statement: one that waits for the lock would still see the events from before.
    query = select(func.max(RunEvent.sequence)).where(RunEvent.run_id == run_id)
    sequence = await session.scalar(query) or 0
    return SavedRun(run_id, sequence, await load_execution(session, run_id))


async def _catch_up(
    session: AsyncSession, known: SavedRun, plan: ExecutionPlan | None
) -> SavedRun | None:
    """Apply what happened since. None: it has to be loaded completely."""
    values = {"run_id": known.id, "known": known.sequence, "limit": MAX_MISSED_EVENTS + 1}
    rows = (await session.execute(_SINCE, values)).all()
    # The remembered event has to be there too. Otherwise this is another history, such as that
    # of a backup.
    if [row.sequence for row in rows] != [known.sequence + i for i in range(len(rows))]:
        return None
    if not rows or len(rows) > MAX_MISSED_EVENTS or (len(rows) > 1 and not plan):
        return None
    execution = known.execution
    for row in rows[1:]:
        event = _event_again(row.type, row.node_id, row.attempt, row.ports)
        if not plan or not event:
            return None
        decision = apply_event(plan, execution, event)
        if decision.ignored:  # Such an event is never saved.
            return None
        execution = decision.execution
    return SavedRun(known.id, rows[-1].sequence, execution) if rows[1:] else known


def _event_again(
    kind: str, node: str | None, attempt: int | None, ports: list[str]
) -> Event | None:
    """What the core was told when this event was saved. None: this release doesn't know it."""
    if node is None or attempt is None:
        if kind == "run_started":
            return StartRun()
        return CancelRun() if kind == "run_cancelled" else None
    if kind == "step_succeeded":
        return StepSucceeded(node, attempt, frozenset(ports))
    if kind == "step_started":
        return StepStarted(node, attempt)
    if kind == "step_failed":
        return StepFailed(node, attempt)
    return StepLost(node, attempt) if kind == "step_lost" else None


async def cancel_run(session: AsyncSession, run_id: UUID) -> Decision:
    """Lock a run and cancel it. The definition isn't needed, so its node types may be unknown."""
    saved = await lock_run(session, run_id)
    decision = cancel(saved.execution)
    if not decision.ignored:
        await _save_cancellation(session, saved, decision)
    return decision


async def record_event(
    session: AsyncSession, plan: ExecutionPlan, run_id: UUID, event: Event, **data: Any
) -> Decision:
    """Lock a run, then save an event. The data is that of save_event."""
    decision, _ = await save_event(session, plan, await lock_run(session, run_id), event, **data)
    return decision


async def save_event(  # noqa: PLR0913 - the last three belong to one kind of event each
    session: AsyncSession,
    plan: ExecutionPlan,
    saved: SavedRun,
    event: Event,
    *,
    outputs: Mapping[str, Any] | None = None,
    failure: Failure | None = None,
    lease: Lease | None = None,
) -> tuple[Decision, SavedRun]:
    """Decide what an event changes in a locked run, and save only that.

    An event that is ignored changes nothing. An impossible one raises ExecutionError. Keep the
    returned state only after the transaction was committed.
    """
    outputs = outputs or {}
    if outputs.keys() != (event.outputs if isinstance(event, StepSucceeded) else set()):
        raise ValueError("the data doesn't match the output ports of the event")
    if isinstance(event, StepFailed) != (failure is not None):
        raise ValueError("a failed step needs a failure, and nothing else has one")
    if isinstance(event, StepStarted) != (lease is not None):
        raise ValueError("a started step needs a lease, and nothing else has one")
    decision = apply_event(plan, saved.execution, event)
    if decision.ignored:
        return decision, saved

    if isinstance(event, CancelRun):
        return decision, await _save_cancellation(session, saved, decision)
    run_id = saved.id
    attempt = event.attempt if isinstance(event, StepStarted) else None
    changes = _step_changes(run_id, decision, attempt)
    now = func.clock_timestamp()
    if isinstance(event, StepStarted) and lease:
        changes.append(
            insert(StepAttempt).values(
                run_id=run_id,
                node_id=event.node,
                attempt=event.attempt,
                started_at=now,
                lease_owner=lease.owner,
                lease_expires_at=lease_end(lease.seconds),
            )
        )
    elif isinstance(event, StepSucceeded | StepFailed | StepLost):
        lost = LEASE_LOST if isinstance(event, StepLost) else None
        outcome = _OUTCOMES[type(event)]
        changes.append(_attempts_closed(run_id, [event.node], outcome, failure or lost))
    changes += [
        insert(StepOutput).values(run_id=run_id, node_id=event.node, port=port, data=data)
        for port, data in outputs.items()
        if isinstance(event, StepSucceeded)
    ]
    step = None if isinstance(event, StartRun) else (event.node, event.attempt)
    kind = _EVENT_TYPES[type(event)]
    return decision, await _save_together(session, saved, decision, changes, kind, step)


async def _save_cancellation(
    session: AsyncSession, saved: SavedRun, decision: Decision
) -> SavedRun:
    changes = _step_changes(saved.id, decision)
    running = [c.node for c in decision.transitions if c.before is StepState.RUNNING]
    if running:
        changes.append(_attempts_closed(saved.id, running, "cancelled"))
    return await _save_together(session, saved, decision, changes, _EVENT_TYPES[CancelRun])


async def recover_run(
    session: AsyncSession, plan: ExecutionPlan, saved: SavedRun
) -> tuple[Decision, SavedRun]:
    """Let the core check a locked run, and save what it finishes. Usually that is nothing."""
    decision = recover(plan, saved.execution)
    if decision.execution == saved.execution:
        return decision, saved
    changes = _step_changes(saved.id, decision)
    return decision, await _save_together(session, saved, decision, changes, "run_recovered")


def lease_end(seconds: float) -> ColumnElement[datetime]:
    """Only the clock of PostgreSQL decides about leases, so other clocks may be wrong."""
    return func.clock_timestamp() + timedelta(seconds=seconds)


def _step_changes(
    run_id: UUID, decision: Decision, attempt: int | None = None
) -> list[Insert | Update]:
    after = decision.execution
    changed = defaultdict(list)
    for node in dict.fromkeys(change.node for change in decision.transitions):
        changed[after.steps[node].state].append(node)
    statements: list[Insert | Update] = []
    for state, nodes in changed.items():
        values: dict[str, Any] = {"state": state}
        if attempt is not None:
            values["attempt"] = attempt
        if state is StepState.READY:
            # It has to be sent, also if this happened before.
            values |= {"dispatched_at": None, "ready_at": func.clock_timestamp()}
        of_run = (Step.run_id == run_id, Step.node_id == func.any(literal(nodes, ARRAY(Text))))
        statements.append(update(Step).where(*of_run).values(values))
    return statements


async def _save_together(  # noqa: PLR0913, PLR0917 - what happened, and what follows from it
    session: AsyncSession,
    saved: SavedRun,
    decision: Decision,
    changes: list[Insert | Update],
    kind: str,
    step: tuple[str, int] | None = None,
) -> SavedRun:
    """Save all changes and the event with one statement.

    The run is locked meanwhile, so each statement less lets the next step of this run go earlier.
    None of the changes touches the same row as another one, which PostgreSQL wouldn't allow.
    """
    state = decision.execution.run
    if state is not saved.execution.run:
        column = "started_at" if state is RunState.RUNNING else "finished_at"
        values = {"state": state, column: func.clock_timestamp()}
        changes = [*changes, update(Run).where(Run.id == saved.id).values(values)]
    sequence = saved.sequence + 1
    others = (change.cte(f"change_{number}") for number, change in enumerate(changes))
    await session.execute(_new_event(saved.id, sequence, kind, step).add_cte(*others))
    return SavedRun(saved.id, sequence, decision.execution)


def _attempts_closed(
    run_id: UUID, nodes: list[str], outcome: str, failure: Failure | None = None
) -> Update:
    error = {}
    if failure:
        error = {
            "error_code": failure.code,
            "error_message": failure.message,
            "error_reference": failure.reference,
        }
    return (
        update(StepAttempt)
        .where(
            StepAttempt.run_id == run_id,
            StepAttempt.node_id == func.any(literal(nodes, ARRAY(Text))),
            StepAttempt.outcome.is_(None),
        )
        .values(outcome=outcome, finished_at=func.clock_timestamp(), **error)
    )


def _new_event(
    run_id: UUID, sequence: int, kind: str, step: tuple[str, int] | None = None
) -> Insert:
    return insert(RunEvent).values(
        run_id=run_id,
        sequence=sequence,
        type=kind,
        node_id=step[0] if step else None,
        attempt=step[1] if step else None,
        occurred_at=func.clock_timestamp(),
    )
