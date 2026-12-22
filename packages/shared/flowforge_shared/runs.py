"""Saves and loads the state of runs. Every rule comes from flowforge_core.planning.

The caller owns the transaction, so what one event changes is saved together or not at all.
"""

from collections import defaultdict
from collections.abc import Mapping
from types import MappingProxyType
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import ARRAY, Text, func, insert, literal, select, update
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.ext.asyncio import AsyncSession

from flowforge_core.planning import (
    CancelRun,
    Decision,
    Event,
    Execution,
    ExecutionPlan,
    StartRun,
    StepFailed,
    StepLost,
    StepStarted,
    StepSucceeded,
    apply_event,
    initial_execution,
)
from flowforge_core.planning import Step as StepStatus
from flowforge_core.states import RunState, StepState
from flowforge_shared.tables import Run, RunEvent, Step, StepAttempt, StepOutput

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


class RunNotFoundError(LookupError):
    pass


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
    await _add_event(session, run_id, "run_created")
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


async def record_event(
    session: AsyncSession,
    plan: ExecutionPlan,
    run_id: UUID,
    event: Event,
    outputs: Mapping[str, Any] | None = None,
) -> Decision:
    """Decide what an event changes, and save only that.

    The run stays locked until the transaction ends, so events of one run are decided one after
    another. An event that is ignored changes nothing. An impossible one raises ExecutionError.
    """
    outputs = outputs or {}
    if outputs.keys() != (event.outputs if isinstance(event, StepSucceeded) else set()):
        raise ValueError("the data doesn't match the output ports of the event")
    locked = await session.scalar(select(Run.id).where(Run.id == run_id).with_for_update())
    if locked is None:
        raise RunNotFoundError
    before = await load_execution(session, run_id)
    decision = apply_event(plan, before, event)
    if decision.ignored:
        return decision

    after = decision.execution
    changed = defaultdict(list)
    for node in dict.fromkeys(change.node for change in decision.transitions):
        changed[after.steps[node].state].append(node)
    for state, nodes in changed.items():
        values: dict[str, Any] = {"state": state}
        if isinstance(event, StepStarted):
            values["attempt"] = event.attempt
        if state is StepState.READY:
            values["dispatched_at"] = None  # It has to be sent again.
        of_run = (Step.run_id == run_id, Step.node_id == func.any(literal(nodes, ARRAY(Text))))
        await session.execute(update(Step).where(*of_run).values(values))

    now = func.clock_timestamp()
    if isinstance(event, StepStarted):
        attempt = {"run_id": run_id, "node_id": event.node, "attempt": event.attempt}
        await session.execute(insert(StepAttempt).values(**attempt, started_at=now))
    elif isinstance(event, StepSucceeded | StepFailed | StepLost):
        await _close_attempts(session, run_id, [event.node], _OUTCOMES[type(event)])
    else:
        running = [c.node for c in decision.transitions if c.before is StepState.RUNNING]
        await _close_attempts(session, run_id, running, "cancelled")
    if outputs:
        rows = [
            {"run_id": run_id, "node_id": getattr(event, "node", None), "port": port, "data": data}
            for port, data in outputs.items()
        ]
        await session.execute(insert(StepOutput), rows)

    if after.run is not before.run:
        times = {"started_at": now} if after.run is RunState.RUNNING else {"finished_at": now}
        await session.execute(update(Run).where(Run.id == run_id).values(state=after.run, **times))
    about = () if isinstance(event, StartRun | CancelRun) else (event.node, event.attempt)
    await _add_event(session, run_id, _EVENT_TYPES[type(event)], *about)
    return decision


async def _close_attempts(
    session: AsyncSession, run_id: UUID, nodes: list[str], outcome: str
) -> None:
    await session.execute(
        update(StepAttempt)
        .where(
            StepAttempt.run_id == run_id,
            StepAttempt.node_id == func.any(literal(nodes, ARRAY(Text))),
            StepAttempt.outcome.is_(None),
        )
        .values(outcome=outcome, finished_at=func.clock_timestamp())
    )


async def _add_event(
    session: AsyncSession,
    run_id: UUID,
    kind: str,
    node: str | None = None,
    attempt: int | None = None,
) -> None:
    last = select(func.coalesce(func.max(RunEvent.sequence), 0)).where(RunEvent.run_id == run_id)
    await session.execute(
        insert(RunEvent).values(
            run_id=run_id,
            sequence=last.scalar_subquery() + 1,
            type=kind,
            node_id=node,
            attempt=attempt,
            occurred_at=func.clock_timestamp(),
        )
    )
