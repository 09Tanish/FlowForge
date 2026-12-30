"""Saves and loads the state of runs. Every rule comes from flowforge_core.planning.

The caller owns the transaction, so what one event changes is saved together or not at all.
"""

import asyncio
from collections import Counter, defaultdict, deque
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import partial
from time import monotonic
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
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from flowforge_core.failures import FailureCode, RunFailureCode
from flowforge_core.planning import (
    SUCCESSFUL,
    CancelRun,
    Decision,
    Event,
    Execution,
    ExecutionPlan,
    RunExpired,
    StartRun,
    StepEvent,
    StepFailed,
    StepLost,
    StepRetryDue,
    StepRetryScheduled,
    StepStarted,
    StepSucceeded,
    apply_event,
    cancel,
    deadline_of,
    decide_failure,
    expire,
    initial_execution,
    is_over,
    is_parked,
    recover,
    wake,
)
from flowforge_core.planning import Step as StepStatus
from flowforge_core.recovery import RunRecord, continue_run, steps_in_doubt
from flowforge_core.retries import FinalReason, Retry
from flowforge_core.states import ExecutionError, ExecutionErrorCode, RunState, StepState
from flowforge_shared import metrics
from flowforge_shared.database import log_when_committed, transaction
from flowforge_shared.metric_catalogue import OTHER
from flowforge_shared.tables import Run, RunEvent, Step, StepAttempt, StepOutput

_EVENT_TYPES: Mapping[type[Event], str] = {
    StartRun: "run_started",
    CancelRun: "run_cancelled",
    RunExpired: "run_expired",
    StepStarted: "step_started",
    StepSucceeded: "step_succeeded",
    StepFailed: "step_failed",
    StepRetryScheduled: "step_retry_scheduled",
    StepRetryDue: "step_retry_due",
    StepLost: "step_lost",
}
_OUTCOMES: Mapping[type[Event], str] = {
    StepSucceeded: "succeeded",
    StepFailed: "failed",
    StepRetryScheduled: "retry_scheduled",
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
# now() is the same in every statement of a transaction, so nothing becomes due in between.
_DUE = text("""
    SELECT run_id, node_id, attempt, retries, retry_at, deadline_at, now() AS now
    FROM steps JOIN runs ON runs.id = run_id
    WHERE steps.state = 'waiting' AND retry_at <= now() AND run_id = ANY(CAST(:runs AS uuid[]))
    ORDER BY retry_at, run_id, node_id LIMIT :limit
""")
# One event for each step, numbered from the last one of its run.
_WAKE = text("""
    WITH due AS (
        SELECT run_id, node_id, attempt,
            row_number() OVER (PARTITION BY run_id ORDER BY node_id) AS place
        FROM unnest(CAST(:runs AS uuid[]), CAST(:nodes AS text[]), CAST(:attempts AS integer[]))
            AS steps (run_id, node_id, attempt)
    ),
    woken AS (
        UPDATE steps SET state = 'ready', retry_at = NULL, dispatched_at = NULL,
            ready_at = clock_timestamp()
        FROM due WHERE steps.run_id = due.run_id AND steps.node_id = due.node_id
    ),
    continued AS (
        UPDATE runs SET parked = false WHERE parked AND id IN (SELECT run_id FROM due)
    )
    INSERT INTO run_events (run_id, sequence, type, node_id, attempt, occurred_at)
    SELECT run_id, place + (
            SELECT max(sequence) FROM run_events WHERE run_events.run_id = due.run_id
        ), 'step_retry_due', node_id, attempt, clock_timestamp()
    FROM due
""")
# The same, for the metrics. A statement still sees the steps as they were before it.
_WAKE_MEASURED = text(f"""{_WAKE.text}
    RETURNING extract(epoch FROM clock_timestamp() - (
        SELECT retry_at FROM steps
        WHERE steps.run_id = run_events.run_id AND steps.node_id = run_events.node_id
    ))
""")  # noqa: S608 - only constants of this module
# Only for the metrics: how many steps of each type were cancelled, and how many while in progress.
_CANCELLED_TYPES = text("""
    SELECT coalesce(node.type, 'other'), count(*), count(*) FILTER (WHERE cancelled.in_progress)
    FROM unnest(CAST(:nodes AS text[]), CAST(:in_progress AS boolean[]))
        AS cancelled (node_id, in_progress)
    LEFT JOIN (
        SELECT one ->> 'id' AS id, (one ->> 'type') || '@' || (one ->> 'type_version') AS type
        FROM runs
        JOIN workflow_versions versions ON versions.workflow_id = runs.workflow_id
            AND versions.version = runs.workflow_version
        CROSS JOIN json_array_elements(versions.definition -> 'nodes') one
        WHERE runs.id = :run_id
    ) node ON node.id = cancelled.node_id
    GROUP BY 1
""")
CANCELLED_TYPES_SECONDS = 10.0


# The input stays in PostgreSQL. A result stays where it is: only the run that has it is noted, so
# that a chain of any length leads there with one step.
_RECOVERY_RUN = text("""
    INSERT INTO runs (id, workflow_id, workflow_version, state, input, recovers_run_id,
        origin_run_id)
    SELECT :new, workflow_id, workflow_version, :state, input, id, coalesce(origin_run_id, id)
    FROM runs WHERE id = :ended
    ON CONFLICT (recovers_run_id) WHERE recovers_run_id IS NOT NULL DO NOTHING
    RETURNING id
""")
_RECOVERY_STEPS = text("""
    INSERT INTO steps (run_id, node_id, state, reused_from_run_id)
    SELECT :new, node_id, following.state,
        CASE following.state
            WHEN 'reused' THEN coalesce(ended.reused_from_run_id, ended.run_id)
        END
    FROM steps ended
    JOIN unnest(CAST(:nodes AS text[]), CAST(:states AS text[])) AS following (node_id, state)
        USING (node_id)
    WHERE ended.run_id = :ended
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
    not_before: float = 0  # Seconds that a service asked to be left alone.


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
    metrics.when_committed(partial(metrics.count, "flowforge_runs_created_total", kind="new"))
    log_when_committed(session, "Run created", event="run_created", run_id=run_id)
    return run_id


async def load_execution(session: AsyncSession, run_id: UUID) -> Execution:
    """Load what the core needs to decide. The data of the steps isn't read."""
    run = await session.scalar(select(Run.state).where(Run.id == run_id))
    if run is None:
        raise RunNotFoundError
    columns = (Step.node_id, Step.state, Step.attempt, Step.retries, Step.reused_from_run_id)
    steps = (await session.execute(select(*columns).where(Step.run_id == run_id))).all()
    # Where each step has its outputs: in this run, or in the one from which it is reused.
    places = {step.node_id: step.reused_from_run_id or run_id for step in steps}
    ports: dict[tuple[UUID, str], set[str]] = defaultdict(set)
    outputs = select(StepOutput.run_id, StepOutput.node_id, StepOutput.port).where(
        StepOutput.run_id.in_({run_id, *places.values()})
    )
    for place, node, port in await session.execute(outputs):
        ports[place, node].add(port)
    loaded = {
        node: StepStatus(
            StepState(state), attempt, frozenset(ports.get((places[node], node), ())), retries
        )
        for node, state, attempt, retries, _ in steps
    }
    return Execution(RunState(run), MappingProxyType(loaded))


@dataclass(frozen=True)
class EndedRun:
    """A run that failed or was cancelled, with what is needed to continue it."""

    id: UUID
    record: RunRecord
    failures: Mapping[str, FailureCode]
    interrupted: frozenset[str]
    in_doubt: tuple[str, ...]  # The steps that need a confirmation.


async def load_ended_run(session: AsyncSession, plan: ExecutionPlan, run_id: UUID) -> EndedRun:
    """Without a lock, because a run that has ended never changes."""
    query = select(StepAttempt.node_id, StepAttempt.outcome, StepAttempt.error_code).where(
        StepAttempt.run_id == run_id, StepAttempt.outcome.in_(("failed", "cancelled"))
    )
    failures, interrupted = {}, set()
    for node, outcome, code in await session.execute(query):
        if outcome == "failed" and code:
            failures[node] = FailureCode(code)
        elif outcome == "cancelled":
            interrupted.add(node)
    execution = await load_execution(session, run_id)
    recover(plan, execution)  # Of a run that has ended, it only checks the state.
    _check_results(plan, execution)
    definition = plan.definition
    # The input isn't needed to decide. It is copied within PostgreSQL.
    record = RunRecord(definition.id, definition.version, None, execution)
    doubtful = steps_in_doubt(plan, execution, failures=failures, interrupted=interrupted)
    return EndedRun(run_id, record, failures, frozenset(interrupted), doubtful)


def _check_results(plan: ExecutionPlan, execution: Execution) -> None:
    """Refuse a result that is gone. The steps that need it would be skipped without a word.

    A node may also send nothing at all. Then the steps after it were skipped, unless the run ended
    before that was decided. Nobody can tell the two apart in that case, so it is refused as well.
    """
    for node, step in execution.steps.items():
        after = (execution.steps[name] for name in plan.graph.successors.get(node, ()))
        if (
            step.state in SUCCESSFUL
            and not step.outputs
            and any(successor.state is not StepState.SKIPPED for successor in after)
        ):
            message = f"the result of step {node!r} is missing"
            raise ExecutionError(ExecutionErrorCode.INCONSISTENT_STATE, message, node)


async def create_recovery_run(
    session: AsyncSession, plan: ExecutionPlan, ended: EndedRun, confirmed: Collection[str]
) -> bool:
    """Create a pending run that continues one that has ended. False: there is one already.

    Raises RecoveryError if it needs another confirmation, before anything is saved. The run that
    has ended isn't locked. The unique index lets only one of several requests succeed.
    """
    following = continue_run(
        plan,
        ended.record,
        failures=ended.failures,
        interrupted=ended.interrupted,
        confirmed=frozenset(confirmed),
    )
    new, execution = uuid4(), following.execution
    # Waits for a simultaneous request for the same run, then does nothing.
    values = {"new": new, "ended": ended.id, "state": execution.run}
    if await session.scalar(_RECOVERY_RUN, values) is None:
        return False
    states = [step.state.value for step in execution.steps.values()]
    values = {"new": new, "ended": ended.id, "nodes": list(execution.steps), "states": states}
    await session.execute(_RECOVERY_STEPS, values)
    await session.execute(_new_event(new, 1, "run_created"))
    metrics.when_committed(partial(metrics.count, "flowforge_runs_created_total", kind="recovery"))
    metrics.when_committed(
        lambda: _count_ended_steps(plan, ((n, step.state) for n, step in execution.steps.items()))
    )
    about = {"event": "run_created", "run_id": new, "recovers_run_id": ended.id}
    log_when_committed(session, "Run created", **about)
    return True


async def lock_run(
    session: AsyncSession,
    run_id: UUID,
    remembered: Remembered | None = None,
    plan: ExecutionPlan | None = None,
) -> SavedRun:
    """Lock a run until the transaction ends, so that its events are decided one after another."""
    with metrics.locking():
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
            how = "remembered" if current is known else "caught_up"
            metrics.count("flowforge_state_loads_total", how=how)
            return current
    metrics.count("flowforge_state_loads_total", how="complete")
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
        of_run: Mapping[str, Event] = {
            "run_started": StartRun(),
            "run_cancelled": CancelRun(),
            "run_expired": RunExpired(),
        }
        return of_run.get(kind)
    if kind == "step_succeeded":
        return StepSucceeded(node, attempt, frozenset(ports))
    of_step: Mapping[str, Event] = {
        "step_started": StepStarted(node, attempt),
        "step_failed": StepFailed(node, attempt),
        "step_retry_scheduled": StepRetryScheduled(node, attempt),
        "step_retry_due": StepRetryDue(node, attempt),
        "step_lost": StepLost(node, attempt),
    }
    return of_step.get(kind)


async def cancel_run(session: AsyncSession, run_id: UUID) -> Decision:
    """Lock a run and cancel it. The definition isn't needed, so its node types may be unknown."""
    saved = await lock_run(session, run_id)
    decision = cancel(saved.execution)
    if not decision.ignored:
        await _save_end(session, saved, decision, CancelRun)
    return decision


async def expire_run(session: AsyncSession, run_id: UUID) -> bool:
    """End a locked run if its deadline has come, and return whether it did.

    Like a cancellation, it needs no definition.
    """
    query = select(Run.state, Run.deadline_at, func.clock_timestamp()).where(Run.id == run_id)
    state, deadline, now = (await session.execute(query)).one()
    if state != RunState.RUNNING or not is_over(deadline, now):
        return False
    saved = await load_locked_run(session, run_id)
    await _save_end(session, saved, expire(saved.execution, deadline, now), RunExpired)
    return True


async def correct_parked(session: AsyncSession, run_id: UUID) -> bool:
    """Compare the saved flag of a run with its steps, and return whether it was wrong."""
    saved = await lock_run(session, run_id)
    parked = is_parked(saved.execution) and saved.execution.run is RunState.RUNNING
    wrong = update(Run).where(Run.id == run_id, Run.parked != parked).values(parked=parked)
    return (await session.execute(wrong.returning(Run.id))).first() is not None


async def wake_runs(
    session: AsyncSession, run_ids: Collection[UUID], limit: int
) -> list[tuple[UUID, StepRetryDue]]:
    """Make steps ready whose next attempt is due, in runs that this transaction has locked.

    The core decides, and needs only the waiting steps for that. So neither the definition nor the
    other steps are loaded.
    """
    due = defaultdict(list)
    for row in await session.execute(_DUE, {"runs": list(run_ids), "limit": limit}):
        due[row.run_id].append(row)
    woken = []
    for run_id, rows in due.items():
        steps = {
            row.node_id: StepStatus(StepState.WAITING, row.attempt, retries=row.retries)
            for row in rows
        }
        times = {row.node_id: row.retry_at for row in rows}
        execution = Execution(RunState.RUNNING, MappingProxyType(steps))
        decision = wake(execution, times, rows[0].now, rows[0].deadline_at)
        woken += [(run_id, StepRetryDue(node, steps[node].attempt)) for node in decision.ready]
    if woken:
        values = {
            "runs": [run_id for run_id, _ in woken],
            "nodes": [event.node for _, event in woken],
            "attempts": [event.attempt for _, event in woken],
        }
        if metrics.is_on():
            lags = (await session.scalars(_WAKE_MEASURED, values)).all()
            metrics.when_committed(partial(_count_woken, lags, monotonic()))
        else:
            await session.execute(_WAKE, values)
    return woken


async def save_failure(  # noqa: PLR0913 - what failed, and what only the caller can know
    session: AsyncSession,
    plan: ExecutionPlan,
    saved: SavedRun,
    step: tuple[str, int],
    failure: Failure,
    *,
    chance: float,
) -> tuple[Decision, SavedRun, Retry | FinalReason | None]:
    """Save what a worker reported about an attempt, together with what follows from it.

    The core decides whether there is another attempt. The chance is a random number from 0 to 1,
    for the delay. Nothing follows if the report is late or a repetition.
    """
    node, attempt = step
    current = saved.execution.steps[node]
    if (current.state, current.attempt) == (StepState.RUNNING, attempt):
        since_the_start = func.clock_timestamp() - StepAttempt.started_at
        first = (StepAttempt.run_id == saved.id, StepAttempt.node_id == node)
        elapsed = select(func.extract("epoch", since_the_start)).where(
            *first, StepAttempt.attempt == 1
        )
        follows = decide_failure(
            plan,
            saved.execution,
            node,
            failure.code,
            elapsed=float((await session.execute(elapsed)).scalar_one()),
            chance=chance,
            not_before=failure.not_before,
        )
        event = (StepRetryScheduled if isinstance(follows, Retry) else StepFailed)(node, attempt)
        return (
            *await save_event(session, plan, saved, event, failure=failure, follows=follows),
            follows,
        )
    # Decided already. What was saved first counts, so nothing is drawn or decided again. The core
    # only says whether this is the same report once more, a late one or a contradiction.
    again = StepRetryScheduled if current.state is StepState.WAITING else StepFailed
    return apply_event(plan, saved.execution, again(node, attempt)), saved, None


async def record_event(
    session: AsyncSession, plan: ExecutionPlan, run_id: UUID, event: Event, **data: Any
) -> Decision:
    """Lock a run, then save an event. The data is that of save_event."""
    decision, _ = await save_event(session, plan, await lock_run(session, run_id), event, **data)
    return decision


async def save_event(  # noqa: PLR0913 - the last four belong to one kind of event each
    session: AsyncSession,
    plan: ExecutionPlan,
    saved: SavedRun,
    event: Event,
    *,
    outputs: Mapping[str, Any] | None = None,
    failure: Failure | None = None,
    follows: Retry | FinalReason | None = None,
    lease: Lease | None = None,
) -> tuple[Decision, SavedRun]:
    """Decide what an event changes in a locked run, and save only that.

    An event that is ignored changes nothing. An impossible one raises ExecutionError. Keep the
    returned state only after the transaction was committed.
    """
    outputs = outputs or {}
    if outputs.keys() != (event.outputs if isinstance(event, StepSucceeded) else set()):
        raise ValueError("the data doesn't match the output ports of the event")
    for kinds, data, what in (
        ((StepFailed, StepRetryScheduled), failure is not None, "a failed attempt has a failure"),
        ((StepFailed,), isinstance(follows, FinalReason), "a failure for good has a reason"),
        ((StepRetryScheduled,), isinstance(follows, Retry), "a planned retry has a delay"),
        ((StepStarted,), lease is not None, "a started step has a lease"),
    ):
        if isinstance(event, kinds) != data:
            raise ValueError(f"{what}, and nothing else has one")
    decision = apply_event(plan, saved.execution, event)
    if decision.ignored:
        return decision, saved

    if isinstance(event, CancelRun | RunExpired):
        return decision, await _save_end(session, saved, decision, type(event))
    run_id, now = saved.id, func.clock_timestamp()
    of_run = _parking(plan, saved.execution, decision.execution)
    kind = _EVENT_TYPES[type(event)]
    if isinstance(event, StartRun):
        if plan.definition.limits.deadline_seconds:
            # The same moment for both, so that the core works out the one from the other.
            started_at = (await session.execute(select(now))).scalar_one()
            of_run |= {"started_at": started_at, "deadline_at": deadline_of(plan, started_at)}
        changes = _step_changes(run_id, decision)
        return decision, await _save_together(session, saved, decision, changes, kind, **of_run)
    of_step: dict[str, Any] = {}
    if isinstance(event, StepStarted):
        of_step = {"attempt": event.attempt}
    elif isinstance(follows, Retry):
        retries = decision.execution.steps[event.node].retries
        of_step = {"retries": retries, "retry_at": now + timedelta(seconds=follows.delay_seconds)}
    changes = _step_changes(run_id, decision, **of_step)
    if lease:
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
    elif type(event) in _OUTCOMES:
        lost = LEASE_LOST if isinstance(event, StepLost) else None
        reason = follows if isinstance(follows, FinalReason) else None
        outcome = _OUTCOMES[type(event)]
        changes.append(_attempts_closed(run_id, [event.node], outcome, failure or lost, reason))
        metrics.when_committed(partial(_count_attempt, plan, decision, event, failure, reason))
    changes += [
        insert(StepOutput).values(run_id=run_id, node_id=event.node, port=port, data=data)
        for port, data in outputs.items()
    ]
    step = (event.node, event.attempt)
    return decision, await _save_together(session, saved, decision, changes, kind, step, **of_run)


async def _save_end(
    session: AsyncSession,
    saved: SavedRun,
    decision: Decision,
    event: type[CancelRun | RunExpired],
) -> SavedRun:
    """Save that a run was ended before its steps could finish."""
    changes = _step_changes(saved.id, decision)
    running = [c.node for c in decision.transitions if c.before is StepState.RUNNING]
    if running:
        changes.append(_attempts_closed(saved.id, running, "cancelled"))
    if isinstance(session.bind, AsyncEngine):
        metrics.when_committed(partial(_count_cancelled_later, session.bind, saved.id, decision))
    of_run: dict[str, Any] = {"parked": False}
    if event is RunExpired:
        of_run["error_code"] = RunFailureCode.DEADLINE_EXCEEDED
    return await _save_together(session, saved, decision, changes, _EVENT_TYPES[event], **of_run)


async def recover_run(
    session: AsyncSession, plan: ExecutionPlan, saved: SavedRun
) -> tuple[Decision, SavedRun]:
    """Let the core check a locked run, and save what it finishes. Usually that is nothing."""
    decision = recover(plan, saved.execution)
    if decision.execution == saved.execution:
        return decision, saved
    changes = _step_changes(saved.id, decision)
    of_run = _parking(plan, saved.execution, decision.execution)
    metrics.when_committed(lambda: _count_ended_steps(plan, _ends(decision)))
    saved = await _save_together(session, saved, decision, changes, "run_recovered", **of_run)
    return decision, saved


def lease_end(seconds: float) -> ColumnElement[datetime]:
    """Only the clock of PostgreSQL decides about leases, so other clocks may be wrong."""
    return func.clock_timestamp() + timedelta(seconds=seconds)


def _parking(plan: ExecutionPlan, before: Execution, after: Execution) -> dict[str, Any]:
    """Whether the run begins or ends to wait only. In most runs no step can ever wait."""
    if not plan.policies:
        return {}
    parked = is_parked(after)
    return {} if parked == is_parked(before) else {"parked": parked}


def _step_changes(run_id: UUID, decision: Decision, **of_step: Any) -> list[Insert | Update]:
    """One statement for each new state. An event that changes more of its step has only one."""
    after = decision.execution
    changed = defaultdict(list)
    for node in dict.fromkeys(change.node for change in decision.transitions):
        changed[after.steps[node].state].append(node)
    statements: list[Insert | Update] = []
    for state, nodes in changed.items():
        values: dict[str, Any] = {"state": state, "retry_at": None, **of_step}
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
    **of_run: Any,
) -> SavedRun:
    """Save all changes and the event with one statement.

    The run is locked meanwhile, so each statement less lets the next step of this run go earlier.
    None of the changes touches the same row as another one, which PostgreSQL wouldn't allow.
    """
    state = decision.execution.run
    if state is not saved.execution.run:
        column = "started_at" if state is RunState.RUNNING else "finished_at"
        of_run = {"state": state, column: func.clock_timestamp(), **of_run}
    if of_run:
        changes = [*changes, update(Run).where(Run.id == saved.id).values(of_run)]
    sequence = saved.sequence + 1
    others = (change.cte(f"change_{number}") for number, change in enumerate(changes))
    event = _new_event(saved.id, sequence, kind, step).add_cte(*others)
    if state is not saved.execution.run:
        # A statement still sees the run as it was before it. So nothing else changes for this.
        since = Run.created_at if state is RunState.RUNNING else Run.started_at
        lasted = func.extract("epoch", func.clock_timestamp() - since)
        about = (select(what).where(Run.id == saved.id) for what in (lasted, Run.recovers_run_id))
        found = await session.execute(event.returning(*(one.scalar_subquery() for one in about)))
        seconds, recovers = found.one()
        code = of_run.get("error_code")
        metrics.when_committed(partial(_count_run, state, code, seconds, recovers))
        _log_run(session, saved.id, decision, code, seconds)
    else:
        await session.execute(event)
    return SavedRun(saved.id, sequence, decision.execution)


def _attempts_closed(
    run_id: UUID,
    nodes: list[str],
    outcome: str,
    failure: Failure | None = None,
    reason: FinalReason | None = None,
) -> Update:
    error = {}
    if failure:
        error = {
            "error_code": failure.code,
            "error_message": failure.message,
            "error_reference": failure.reference,
            "final_reason": reason,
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


def node_type(plan: ExecutionPlan, node: str) -> str:
    """The type of a step as the metrics name it."""
    contract = plan.contracts[node]
    return f"{contract.name}@{contract.version}"


def _log_run(
    session: AsyncSession, run_id: UUID, decision: Decision, code: str | None, seconds: float | None
) -> None:
    lasted = None if seconds is None else round(float(seconds) * 1000)
    about: dict[str, object] = {"run_id": run_id, "steps": len(decision.execution.steps)}
    state = decision.execution.run
    if state is RunState.RUNNING:
        log_when_committed(session, "Run started", event="run_started", queue_ms=lasted, **about)
        return
    about |= {"state": state, "code": code, "duration_ms": lasted}  # Null: it never started.
    log_when_committed(session, "Run finished", event="run_finished", **about)


# What follows is only called after a commit, by metrics.when_committed.


def _count_run(
    state: RunState, code: str | None, seconds: float | None, recovers: UUID | None
) -> None:
    if state is RunState.RUNNING:
        metrics.count("flowforge_runs_started_total")
        metrics.observe("flowforge_run_queue_seconds", float(seconds or 0))
        return
    code = code or ("step_failed" if state is RunState.FAILED else "none")
    metrics.count("flowforge_runs_finished_total", state=state, code=code)
    if seconds is not None:  # It may be cancelled before it starts.
        metrics.observe("flowforge_run_duration_seconds", float(seconds), state=state)
    if recovers:
        metrics.count("flowforge_recovery_runs_finished_total", state=state)


def _ends(decision: Decision) -> Iterable[tuple[str, StepState]]:
    return ((change.node, change.after) for change in decision.transitions)


def _count_ended_steps(plan: ExecutionPlan, steps: Iterable[tuple[str, StepState]]) -> None:
    ended = Counter((node_type(plan, node), state) for node, state in steps if state.is_terminal)
    for (kind, state), number in ended.items():
        metrics.count("flowforge_steps_finished_total", number, node_type=kind, state=state)


def _count_attempt(
    plan: ExecutionPlan,
    decision: Decision,
    event: StepEvent,
    failure: Failure | None,
    reason: FinalReason | None,
) -> None:
    """Count the end of an attempt, and the steps that ended because of it."""
    _count_ended_steps(plan, _ends(decision))
    kind = node_type(plan, event.node)
    metrics.count("flowforge_step_attempts_total", node_type=kind, outcome=_OUTCOMES[type(event)])
    if failure and reason:
        metrics.count(
            "flowforge_steps_failed_total", node_type=kind, code=failure.code, reason=reason
        )
    elif failure:
        metrics.count("flowforge_step_retries_total", node_type=kind, code=failure.code)
    step = decision.execution.steps[event.node]
    if step.retries and step.state in (StepState.SUCCEEDED, StepState.FAILED):
        metrics.count("flowforge_retried_steps_total", node_type=kind, state=step.state)


def _count_woken(lags: Collection[float], measured_at: float) -> None:
    until_committed = monotonic() - measured_at
    metrics.count("flowforge_step_retries_due_total", len(lags))
    for lag in lags:
        metrics.observe("flowforge_retry_lag_seconds", float(lag) + until_committed)


_counting: set[asyncio.Task[None]] = set()  # Python itself only remembers a task weakly.
_to_count: deque[tuple[AsyncEngine, UUID, Decision]] = deque()


def _count_cancelled_later(engine: AsyncEngine, run_id: UUID, decision: Decision) -> None:
    """Nobody waits for this. The cancellation is saved, and never depended on the types."""
    _to_count.append((engine, run_id, decision))
    if all(task.done() for task in _counting):
        task = asyncio.create_task(_count_all_cancelled())
        _counting.add(task)
        task.add_done_callback(_counting.discard)


async def _count_all_cancelled() -> None:
    """One after another, so that very many cancellations leave the connections to the others."""
    while _to_count:
        await _count_cancelled(*_to_count.popleft())


async def close_database(engine: AsyncEngine) -> None:
    """At the end of a process. Without this, the counting could open a connection afterwards."""
    _to_count.clear()
    for task in _counting:
        task.cancel()
    await asyncio.gather(*_counting, return_exceptions=True)
    await engine.dispose()


async def _count_cancelled(engine: AsyncEngine, run_id: UUID, decision: Decision) -> None:
    cancelled = {c.node: c.before is StepState.RUNNING for c in decision.transitions}
    values = {
        "run_id": run_id,
        "nodes": list(cancelled),
        "in_progress": list(cancelled.values()),
    }
    try:
        async with transaction(engine, CANCELLED_TYPES_SECONDS, "snapshot") as session:
            found = [tuple(row) for row in await session.execute(_CANCELLED_TYPES, values)]
    except Exception:  # Only the types are missing then.
        found = [(OTHER, len(cancelled), sum(cancelled.values()))]
    for kind, steps, attempts in found:
        metrics.count(
            "flowforge_steps_finished_total", steps, node_type=kind, state=StepState.CANCELLED
        )
        if attempts:
            metrics.count(
                "flowforge_step_attempts_total", attempts, node_type=kind, outcome="cancelled"
            )
