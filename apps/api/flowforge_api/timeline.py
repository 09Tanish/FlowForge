"""Where the time of a run went. docs/development/slow-runs.md is the guide to it.

Everything comes from what was saved anyway. A time that wasn't saved is null, never zero.
"""

import asyncio
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select, text

from flowforge_api.database import transaction
from flowforge_api.requests import Cursor, Limit, Moment, Number, decode_cursor, encode_cursor
from flowforge_api.runs import find_nodes, run_not_found
from flowforge_core.definition import Identifier
from flowforge_core.failures import FailureCode
from flowforge_core.states import RunState, StepState
from flowforge_core.timeline import AttemptTimes, Phase, Spent, spans_of, time_spent
from flowforge_shared.tables import Run, RunEvent, Step, StepAttempt

SLOWEST_SHOWN = 10

router = APIRouter(tags=["runs"])


class EntryPhase(StrEnum):
    FINISHED = "finished"
    WAITING_FOR_WORKER = "waiting_for_worker"
    EXECUTING = "executing"
    WAITING_FOR_RETRY = "waiting_for_retry"


class TimelineEntry(BaseModel):
    node_id: str
    name: str
    type: str
    attempt: int
    phase: EntryPhase = Field(description="Anything but finished is still going on")
    outcome: str | None
    error_code: FailureCode | None
    worker: UUID | None = Field(description="Also in the log of that worker")
    ready_at: datetime | None = Field(description="Null if it wasn't saved")
    dispatched_at: datetime | None = Field(
        description="When it was last sent to the workers. Only known for the latest attempt"
    )
    started_at: datetime | None
    finished_at: datetime | None
    retry_at: datetime | None = Field(description="When the next attempt is due, while it waits")
    queue_ms: int | None
    executing_ms: int | None
    retry_ms: int | None


class PhasesResponse(BaseModel):
    """Each moment of the run counts once, so this adds up to elapsed_ms."""

    place: int
    queue: int
    executing: int
    lost: int
    retry: int
    other: int


class WorkResponse(BaseModel):
    """The sum of all steps. More than the elapsed time, if steps overlapped."""

    queue: int
    executing: int
    lost: int
    retry: int


class TimelineResponse(BaseModel):
    run_id: UUID
    state: RunState
    as_of: datetime
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    elapsed_ms: int
    phases: PhasesResponse
    work: WorkResponse
    main_phase: Phase | None
    attempts: int
    lost_attempts: int
    retries: int
    slowest: list[TimelineEntry] = Field(description="The longest executions, longest first")
    items: list[TimelineEntry]
    next_cursor: str | None


Rows = Sequence[Any]  # Rows of the queries below.


@dataclass(frozen=True)
class _Entry:
    """One attempt, or the next one of a step that is ready."""

    node_id: str
    attempt: int
    phase: EntryPhase
    times: AttemptTimes
    outcome: str | None = None
    error_code: str | None = None
    worker: UUID | None = None
    dispatched_at: datetime | None = None
    retry_at: datetime | None = None


ATTEMPTS = select(
    StepAttempt.node_id,
    StepAttempt.attempt,
    StepAttempt.outcome,
    StepAttempt.error_code,
    StepAttempt.lease_owner,
    StepAttempt.started_at,
    StepAttempt.finished_at,
)
# Steps that wait for others, were skipped or reused have no time of their own here.
STEPS = select(
    Step.node_id, Step.state, Step.attempt, Step.ready_at, Step.dispatched_at, Step.retry_at
).where((Step.attempt > 0) | (Step.state == StepState.READY))


@router.get("/runs/{run_id}/timeline", summary="Show where the time of a run went")
async def read_timeline(
    request: Request, run_id: UUID, limit: Limit = 50, cursor: Cursor = None
) -> TimelineResponse:
    after = decode_cursor(cursor, tuple[Moment | Literal[""], Identifier, Number])
    columns = (Run.state, Run.created_at, Run.started_at, Run.finished_at)
    due = select(RunEvent.node_id, RunEvent.attempt, RunEvent.occurred_at).where(
        RunEvent.run_id == run_id, RunEvent.type == "step_retry_due"
    )
    async with transaction(request) as session:
        # All of it as it was at one moment, while the engine goes on.
        await session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        steps = (await session.execute(STEPS.where(Step.run_id == run_id))).all()
        attempts = (await session.execute(ATTEMPTS.where(StepAttempt.run_id == run_id))).all()
        ended = (await session.execute(due)).all()
        now = func.clock_timestamp().label("now")
        run = (await session.execute(select(*columns, now).where(Run.id == run_id))).one_or_none()
        if run is None:
            raise run_not_found()
        until = run.finished_at or run.now

        def calculate() -> tuple[list[_Entry], Spent, list[_Entry]]:
            entries = _entries(steps, attempts, ended)
            spent = time_spent(run.created_at, run.started_at, until, (e.times for e in entries))
            return entries, spent, _slowest(entries, until)

        # In a thread, because ten thousand steps take long enough to delay other requests.
        entries, spent, slowest = await asyncio.to_thread(calculate)
        rest = [entry for entry in entries if _position(entry) > _start(after)]
        page = rest[:limit]
        nodes = await find_nodes(session, run_id, [e.node_id for e in (*page, *slowest)])
    return TimelineResponse(
        run_id=run_id,
        state=run.state,
        as_of=run.now,
        created_at=run.created_at,
        started_at=run.started_at,
        finished_at=run.finished_at,
        elapsed_ms=_milliseconds(until - run.created_at),
        phases=PhasesResponse(**{p.value: _milliseconds(t) for p, t in spent.phases.items()}),
        work=WorkResponse(**{p.value: _milliseconds(t) for p, t in spent.work.items()}),
        main_phase=spent.main_phase,
        attempts=len(attempts),
        lost_attempts=sum(a.outcome == "lost" for a in attempts),
        retries=sum(a.outcome == "retry_scheduled" for a in attempts),
        slowest=[_describe(entry, until, nodes) for entry in slowest],
        items=[_describe(entry, until, nodes) for entry in page],
        next_cursor=_cursor(page[-1]) if len(rest) > limit else None,
    )


def _entries(steps: Rows, attempts: Rows, ended: Rows) -> list[_Entry]:
    due = {(row.node_id, row.attempt): row.occurred_at for row in ended}
    of_step = defaultdict(list)
    for attempt in attempts:
        of_step[attempt.node_id].append(attempt)
    entries = []
    for step in steps:
        ready_at: datetime | None = None  # Of the first of several attempts, nobody knows it.
        for attempt in sorted(of_step[step.node_id], key=lambda row: row.attempt):
            key = (step.node_id, attempt.attempt)
            is_latest = attempt.attempt == step.attempt
            # Once the step is ready again, the row of the step is about the next attempt.
            is_described = is_latest and step.state != StepState.READY
            waits = is_latest and step.state == StepState.WAITING
            is_lost = attempt.outcome == "lost"
            times = AttemptTimes(
                ready_at=step.ready_at if is_described else ready_at,
                started_at=attempt.started_at,
                finished_at=attempt.finished_at,
                is_lost=is_lost,
                waits_for_retry=attempt.outcome == "retry_scheduled",
                retry_due_at=due.get(key),
            )
            phase = EntryPhase.FINISHED if attempt.finished_at else EntryPhase.EXECUTING
            entries.append(
                _Entry(
                    *key,
                    EntryPhase.WAITING_FOR_RETRY if waits else phase,
                    times,
                    attempt.outcome,
                    attempt.error_code,
                    attempt.lease_owner,
                    step.dispatched_at if is_described else None,
                    step.retry_at if waits else None,
                )
            )
            ready_at = attempt.finished_at if is_lost else due.get(key)
        if step.state == StepState.READY:
            times = AttemptTimes(step.ready_at or ready_at, None, None)
            waiting = EntryPhase.WAITING_FOR_WORKER
            entries.append(
                _Entry(
                    step.node_id, step.attempt + 1, waiting, times, dispatched_at=step.dispatched_at
                )
            )
    return sorted(entries, key=_position)


def _slowest(entries: list[_Entry], until: datetime) -> list[_Entry]:
    started = [entry for entry in entries if entry.times.started_at]
    started.sort(key=lambda e: _duration(e, until, Phase.EXECUTING, Phase.LOST) or timedelta())
    return started[: -SLOWEST_SHOWN - 1 : -1]


Position = tuple[bool, str, str, int]


def _position(entry: _Entry) -> Position:
    """In the order in which they started. What hasn't started yet comes last."""
    started = entry.times.started_at
    return (started is None, _text(started), entry.node_id, entry.attempt)


def _start(after: tuple[Moment | Literal[""], str, int] | None) -> Position:
    if after is None:
        return (False, "", "", 0)
    started, node_id, attempt = after
    return (not started, _text(started or None), node_id, attempt)


def _text(moment: datetime | None) -> str:
    return moment.isoformat(timespec="microseconds") if moment else ""


def _cursor(entry: _Entry) -> str:
    return encode_cursor(_text(entry.times.started_at), entry.node_id, entry.attempt)


def _duration(entry: _Entry, until: datetime, *phases: Phase) -> timedelta | None:
    spans = spans_of(entry.times, until)
    return next((end - begin for phase, begin, end in spans if phase in phases), None)


def _milliseconds(duration: timedelta) -> int:
    return round(duration / timedelta(milliseconds=1))


def _describe(entry: _Entry, until: datetime, nodes: dict[str, dict[str, str]]) -> TimelineEntry:
    def lasted(*phases: Phase) -> int | None:
        duration = _duration(entry, until, *phases)
        return None if duration is None else _milliseconds(duration)

    return TimelineEntry.model_validate(
        {
            **nodes[entry.node_id],
            "node_id": entry.node_id,
            "attempt": entry.attempt,
            "phase": entry.phase,
            "outcome": entry.outcome,
            "error_code": entry.error_code,
            "worker": entry.worker,
            "ready_at": entry.times.ready_at,
            "dispatched_at": entry.dispatched_at,
            "started_at": entry.times.started_at,
            "finished_at": entry.times.finished_at,
            "retry_at": entry.retry_at,
            "queue_ms": lasted(Phase.QUEUE),
            "executing_ms": lasted(Phase.EXECUTING, Phase.LOST),
            "retry_ms": lasted(Phase.RETRY),
        }
    )
