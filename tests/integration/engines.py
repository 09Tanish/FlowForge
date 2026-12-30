"""What the tests of the engine have in common."""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from datetime import datetime
from itertools import pairwise
from typing import Any
from uuid import UUID, uuid4

from helpers import START, edge, pages, published, start
from httpx import AsyncClient
from pytest import MonkeyPatch
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession

from flowforge_core.builtin import BUILTIN_TYPES
from flowforge_core.contracts import NodeRegistry
from flowforge_core.definition import read_definition
from flowforge_core.planning import (
    CancelRun,
    Decision,
    Event,
    Execution,
    ExecutionPlan,
    RunExpired,
    StartRun,
    Step,
    StepFailed,
    StepLost,
    StepRetryDue,
    StepRetryScheduled,
    StepStarted,
    StepSucceeded,
    apply_event,
    initial_execution,
    is_parked,
    plan_execution,
    recover,
)
from flowforge_core.states import RunState, StepState
from flowforge_engine.config import EngineSettings
from flowforge_engine.dispatcher import Dispatcher
from flowforge_engine.handlers import BUILTIN_HANDLERS, Handlers
from flowforge_engine.main import run_engine
from flowforge_engine.orchestrator import Orchestrator
from flowforge_engine.storage import Loop, Storage
from flowforge_engine.stream import TaskStream
from flowforge_engine.worker import Claim, Worker
from flowforge_shared.runs import load_execution

ALL_DUE = "UPDATE steps SET retry_at = now() WHERE state = 'waiting'"
FINAL = {"succeeded", "failed", "cancelled"}
ENDS = ("step_succeeded", "step_failed", "step_retry_scheduled", "step_lost")


def node(name: str, kind: str = "pass_through", **settings: Any) -> dict[str, Any]:
    described = {"id": name, "type": f"core.{kind}", "type_version": 1, "name": name}
    return described | ({"settings": settings} if settings else {})


def workflow(*nodes: dict[str, Any], edges: list[str], **more: Any) -> dict[str, Any]:
    """Edges look like "a b" or, for another port, "a:true b". It has format 2 if it needs it."""
    connections = []
    for number, connection in enumerate(edges):
        source, target = connection.split()
        name, _, port = source.partition(":")
        connections.append(edge(name, target, port or "main") | {"id": f"e{number}"})
    if more or any("retry" in described for described in nodes):
        more["schema_version"] = 2
    return {"name": "Example", "nodes": [START, *nodes], "edges": connections, **more}


def chain(length: int) -> dict[str, Any]:
    names = [f"s{number:05}" for number in range(length)]
    pairs = zip(["start", *names], names, strict=False)
    return workflow(*map(node, names), edges=[f"{a} {b}" for a, b in pairs])


def fan_out(width: int) -> dict[str, Any]:
    """Steps that can all be executed at the same time."""
    names = [f"s{number:05}" for number in range(width)]
    return workflow(*map(node, names), edges=[f"start {name}" for name in names])


@dataclass(frozen=True)
class Runs:
    """Submits runs through the API, and inspects them."""

    api: AsyncClient
    database: AsyncEngine

    async def submit(self, body: dict[str, Any], run_input: Any = None) -> str:
        created = await start(self.api, await published(self.api, body), input=run_input or {})
        return str(created["id"])

    async def read(self, run_id: str) -> dict[str, Any]:
        response = await self.api.get(f"/runs/{run_id}")
        assert response.status_code == 200, response.text
        return dict(response.json())

    async def finish(self, run_id: str, seconds: float = 30) -> str:
        """Wait for the end, check what must always hold, and return the final state."""
        await self.wait(lambda: self.has_ended(run_id), seconds)
        await self.check(run_id)
        return str((await self.read(run_id))["state"])

    async def has_ended(self, run_id: str) -> bool:
        return (await self.read(run_id))["state"] in FINAL

    @staticmethod
    async def wait(condition: Callable[[], Awaitable[bool]], seconds: float = 30) -> None:
        async with asyncio.timeout(seconds):
            while not await condition():  # noqa: ASYNC110 - it is in the database
                await asyncio.sleep(0.05)

    async def wait_for_step(self, run_id: str, name: str, state: str) -> None:
        async def reached() -> bool:
            return (await self.steps(run_id))[name][0] == state

        await self.wait(reached)

    async def steps(self, run_id: str) -> dict[str, tuple[str, int]]:
        found = await pages(self.api, f"/runs/{run_id}/steps", limit=100)
        return {step["node_id"]: (step["state"], step["attempt"]) for step in found}

    async def step(self, run_id: str, name: str) -> dict[str, Any]:
        response = await self.api.get(f"/runs/{run_id}/steps/{name}")
        assert response.status_code == 200, response.text
        return dict(response.json())

    async def rows(self, query: str, **values: Any) -> list[tuple[Any, ...]]:
        async with self.database.begin() as connection:
            result = await connection.execute(text(query), values)
            return [tuple(row) for row in result] if result.returns_rows else []

    async def outputs(self, run_id: str) -> dict[str, Any]:
        query = "SELECT node_id, port, data FROM step_outputs WHERE run_id = :id"
        return {
            name if port == "main" else f"{name}:{port}": data
            for name, port, data in await self.rows(query, id=UUID(run_id))
        }

    async def check(self, run_id: str) -> None:
        """Check the promises of the engine against everything that was saved about a run."""
        run = await self.read(run_id)
        path = f"/workflows/{run['workflow_id']}/versions/{run['workflow_version']}"
        document = (await self.api.get(path)).json()["definition"]
        plan = plan_execution(read_definition(document), BUILTIN_TYPES)
        async with AsyncSession(self.database) as session:
            execution = await load_execution(session, UUID(run_id))
        assert recover(plan, execution) == Decision(execution), "the saved state is incomplete"
        flag = await self.rows("SELECT parked FROM runs WHERE id = :id", id=UUID(run_id))
        assert flag == [(is_parked(execution),)], "the flag contradicts the steps"

        events = await pages(self.api, f"/runs/{run_id}/events", limit=100)
        assert [event["sequence"] for event in events] == list(range(1, len(events) + 1))
        # Not as text: a time without a fraction of a second has none in the answer.
        times = [datetime.fromisoformat(event["occurred_at"]) for event in events]
        assert [pair for pair in pairwise(times) if pair[0] > pair[1]] == []
        succeeded: set[str] = set()
        open_attempts: set[tuple[str, int]] = set()
        for event in events:
            name, attempt = event["node_id"], event["attempt"]
            if event["type"] == "step_started":
                sources = {e.source for e in plan.definition.edges if e.target == name}
                assert sources <= succeeded | {
                    n for n, s in execution.steps.items() if s.state in ("skipped", "reused")
                }, f"{name} started before its dependencies"
                assert name not in succeeded
                open_attempts.add((name, attempt))
            elif event["type"] in ENDS:
                open_attempts.remove((name, attempt))
                if event["type"] == "step_succeeded":
                    succeeded.add(name)
        if execution.run != "cancelled" and run["error_code"] is None:
            assert not open_attempts
        with_output = {n for n, s in execution.steps.items() if s.outputs and s.state != "reused"}
        assert with_output <= succeeded, "an output without a success"
        await self._replay(run_id, plan, events)

    async def _beginning(self, run_id: str, plan: ExecutionPlan) -> Execution:
        ended = (await self.read(run_id))["recovers_run_id"]
        if ended is None:
            return initial_execution(plan)
        async with AsyncSession(self.database) as session:
            before = (await load_execution(session, UUID(ended))).steps
        return Execution(RunState.PENDING, {n: _taken_over(step) for n, step in before.items()})

    async def _replay(self, run_id: str, plan: ExecutionPlan, events: list[dict[str, Any]]) -> None:
        """The core has to reach the saved state from the saved events alone."""
        key = UUID(run_id)
        async with AsyncSession(self.database) as session:
            saved = await load_execution(session, key)
        execution = await self._beginning(run_id, plan)
        assert events[0]["type"] == "run_created"
        for event in events[1:]:
            name, attempt = event["node_id"], event["attempt"]
            if event["type"] == "run_recovered":
                execution = recover(plan, execution).execution
                continue
            happened: Event
            match event["type"]:
                case "run_started":
                    happened = StartRun()
                case "run_cancelled":
                    happened = CancelRun()
                case "run_expired":
                    happened = RunExpired()
                case "step_started":
                    happened = StepStarted(name, attempt)
                case "step_succeeded":
                    happened = StepSucceeded(name, attempt, saved.steps[name].outputs)
                case "step_failed":
                    happened = StepFailed(name, attempt)
                case "step_retry_scheduled":
                    happened = StepRetryScheduled(name, attempt)
                case "step_retry_due":
                    happened = StepRetryDue(name, attempt)
                case "step_lost":
                    happened = StepLost(name, attempt)
            decision = apply_event(plan, execution, happened)
            assert decision.ignored is None, f"{event} should not have been saved"
            execution = decision.execution
        assert execution == saved, "the events and the saved state contradict each other"

        # Every attempt ended the way its event says, and at most one was accepted.
        ends = {
            (e["node_id"], e["attempt"]): e["type"][5:]
            for e in events
            if e["node_id"] and e["type"] != "step_retry_due"
        }
        attempts = await self.rows(
            "SELECT node_id, attempt, outcome, final_reason FROM step_attempts WHERE run_id = :id",
            id=key,
        )
        for name, attempt, outcome, reason in attempts:
            end = ends.pop((name, attempt))
            assert outcome == {"started": "cancelled"}.get(end, end)
            assert (reason is not None) == (outcome == "failed")
        assert not ends, "an event without an attempt"
        accepted = [name for name, _, outcome, _ in attempts if outcome in ("succeeded", "failed")]
        assert len(accepted) == len(set(accepted))


def _taken_over(step: Step) -> Step:
    """What a recovery run begins with, written down again for the tests."""
    match step.state:
        case StepState.SUCCEEDED | StepState.REUSED:
            return Step(StepState.REUSED, 0, step.outputs)
        case StepState.SKIPPED:
            return Step(StepState.SKIPPED)
        case _:
            return Step(StepState.PENDING)


def replacing(run: Any, *, kind: str = "pass_through") -> Handlers:
    return {**BUILTIN_HANDLERS, (f"core.{kind}", 1): run}


def give_effects(monkeypatch: MonkeyPatch) -> None:
    """Let the contract say that a node that passes its input through must not be repeated."""
    known = [BUILTIN_TYPES.latest(name) for name in BUILTIN_TYPES.names]
    types = [replace(t, repeatable=t.name != "core.pass_through") for t in known]
    monkeypatch.setattr("flowforge_engine.storage.BUILTIN_TYPES", NodeRegistry(types))


async def copy_run(runs: Runs, run_id: str, number: int) -> None:
    """Add more runs that are exactly as far as this one, with everything that is saved of them."""
    async with runs.database.begin() as connection:
        await connection.execute(
            text(
                "CREATE TEMPORARY TABLE copies ON COMMIT DROP AS "
                "SELECT gen_random_uuid() AS new FROM generate_series(1, :number)"
            ),
            {"number": number},
        )
        for table, key in (
            ("runs", "id"),
            ("steps", "run_id"),
            ("step_attempts", "run_id"),
            ("step_outputs", "run_id"),
            ("run_events", "run_id"),
        ):
            changes = f"jsonb_build_object('{key}', new, 'idempotency_key', new)"
            await connection.execute(
                text(
                    f"INSERT INTO {table} SELECT copy.* FROM {table} one CROSS JOIN copies "  # noqa: S608
                    f"CROSS JOIN LATERAL jsonb_populate_record(one, {changes}) copy "
                    f"WHERE one.{key} = :id"
                ),
                {"id": UUID(run_id)},
            )


LOCK = text("SELECT 1 FROM runs WHERE id = :id FOR UPDATE")
QUEUE = """
    SELECT count(*) FROM pg_stat_activity
    WHERE datname = current_database() AND wait_event_type = 'Lock'
"""


@asynccontextmanager
async def using(runs: Runs, run_id: str) -> AsyncIterator[AsyncConnection]:
    """Hold the lock on a run, as a worker does that saves something."""
    async with runs.database.begin() as connection:
        await connection.execute(LOCK, {"id": UUID(run_id)})
        yield connection


async def queued[T](runs: Runs, action: Coroutine[Any, Any, T], place: int = 1) -> asyncio.Task[T]:
    """Begin something, and return when PostgreSQL has put it into the queue for the lock."""
    task = asyncio.create_task(action)

    async def is_waiting() -> bool:
        return task.done() or await runs.rows(QUEUE) == [(place,)]

    await runs.wait(is_waiting, 9)
    assert not task.done(), "it didn't wait for its turn"
    return task


async def expire(runs: Runs) -> None:
    """End every lease.

    Unlike FlowForge, this doesn't lock the runs first. So it may deadlock with a worker that saves
    several results. PostgreSQL then ends one of the two, and this tries again.
    """
    query = (
        "UPDATE step_attempts SET lease_expires_at = now() - interval '1 s' WHERE outcome IS NULL"
    )
    while True:
        try:
            await runs.rows(query)
        except OperationalError as error:
            if "deadlock detected" not in str(error):
                raise
        else:
            return


async def hide_type(
    runs: Runs, run_id: str, change: str = "replace(definition::text, 'core.pass', 'core.gone')"
) -> None:
    """Make a version look like one of another release, which has other node types."""
    update = f"""
        UPDATE workflow_versions SET definition = ({change})::json
        WHERE workflow_id = (SELECT workflow_id FROM runs WHERE id = '{UUID(run_id)}')
    """  # noqa: S608 - only constants of the tests
    # Versions can't be changed, so the test has to switch their protection off.
    await runs.rows(f"DO $$ BEGIN SET LOCAL session_replication_role = replica; {update}; END $$")


@asynccontextmanager
async def running(
    settings: EngineSettings, handlers: Handlers = BUILTIN_HANDLERS
) -> AsyncIterator[None]:
    """A complete engine in this process."""
    stopping = asyncio.Event()
    task = asyncio.create_task(run_engine(settings, stopping, handlers))
    try:
        yield
    finally:
        stopping.set()
        await task


class Parts:
    """The parts of an engine, for tests that decide what happens when."""

    def __init__(
        self,
        database: AsyncEngine,
        settings: EngineSettings,
        handlers: Handlers = BUILTIN_HANDLERS,
    ) -> None:
        self.storage = Storage(database, settings)
        self.orchestrator = Orchestrator(self.storage, handlers)
        owner = uuid4()
        self.stream = TaskStream(settings, owner)
        self.dispatcher = Dispatcher(self.storage, self.stream)
        loop = Loop("worker", self.storage, asyncio.Event())
        self.worker = Worker(self.storage, handlers, loop, self.stream, owner)

    async def next_claim(self) -> Claim | None:
        """Claim what the dispatcher would send first, without the way through Redis."""
        waiting = await self.dispatcher.find()
        return await self.worker.claim(waiting[0].message) if waiting else None

    async def claim(self) -> Claim:
        claim = await self.next_claim()
        assert claim
        return claim

    async def deliver(self) -> None:
        """Send what is ready through Redis, and let the worker begin with it."""
        while not self.worker._tasks:
            await self.dispatcher.work()
            await self.worker.work()

    async def close(self) -> None:
        await self.stream.close()

    async def complete(self, *nodes: str) -> None:
        """Execute exactly these steps, in this order."""
        for name in nodes:
            claim = await self.claim()
            assert claim.node == name
            await self.worker._handle(claim)


async def play(runs: Runs, parts: Parts, run_id: str) -> str:
    """Execute everything that becomes ready, and don't wait for the delays before retries."""
    async with asyncio.timeout(60):  # A run that can't go on fails its test, instead of hanging.
        while not await runs.has_ended(run_id):
            await runs.rows(ALL_DUE)
            await parts.orchestrator.work()
            while claim := await parts.next_claim():
                await parts.worker._handle(claim)
    return await runs.finish(run_id)
