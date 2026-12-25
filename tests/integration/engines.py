"""What the tests of the engine have in common."""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from typing import Any
from uuid import UUID, uuid4

from helpers import START, edge, pages, published, start
from httpx import AsyncClient
from pytest import MonkeyPatch
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from flowforge_core.builtin import BUILTIN_TYPES
from flowforge_core.contracts import NodeRegistry
from flowforge_core.definition import WorkflowDefinition
from flowforge_core.json_values import parse_strictly
from flowforge_core.planning import (
    CancelRun,
    Decision,
    Event,
    ExecutionPlan,
    StartRun,
    StepFailed,
    StepLost,
    StepStarted,
    StepSucceeded,
    apply_event,
    initial_execution,
    plan_execution,
    recover,
)
from flowforge_engine.config import EngineSettings
from flowforge_engine.dispatcher import Dispatcher
from flowforge_engine.handlers import BUILTIN_HANDLERS, Handlers
from flowforge_engine.main import run_engine
from flowforge_engine.orchestrator import Orchestrator
from flowforge_engine.storage import Loop, Storage
from flowforge_engine.stream import TaskStream
from flowforge_engine.worker import Claim, Worker
from flowforge_shared.runs import load_execution

FINAL = {"succeeded", "failed", "cancelled"}


def node(name: str, kind: str = "pass_through", **settings: Any) -> dict[str, Any]:
    described = {"id": name, "type": f"core.{kind}", "type_version": 1, "name": name}
    return described | ({"settings": settings} if settings else {})


def workflow(*nodes: dict[str, Any], edges: list[str]) -> dict[str, Any]:
    """Edges look like "a b" or, for another port, "a:true b"."""
    connections = []
    for number, connection in enumerate(edges):
        source, target = connection.split()
        name, _, port = source.partition(":")
        connections.append(edge(name, target, port or "main") | {"id": f"e{number}"})
    return {"name": "Example", "nodes": [START, *nodes], "edges": connections}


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
        plan = plan_execution(parse_strictly(WorkflowDefinition, document), BUILTIN_TYPES)
        async with AsyncSession(self.database) as session:
            execution = await load_execution(session, UUID(run_id))
        assert recover(plan, execution) == Decision(execution), "the saved state is incomplete"

        events = await pages(self.api, f"/runs/{run_id}/events", limit=100)
        assert [event["sequence"] for event in events] == list(range(1, len(events) + 1))
        times = [event["occurred_at"] for event in events]
        assert times == sorted(times)
        succeeded: set[str] = set()
        open_attempts: set[tuple[str, int]] = set()
        for event in events:
            name, attempt = event["node_id"], event["attempt"]
            if event["type"] == "step_started":
                sources = {e.source for e in plan.definition.edges if e.target == name}
                assert sources <= succeeded | {
                    n for n, s in execution.steps.items() if s.state == "skipped"
                }, f"{name} started before its dependencies"
                assert name not in succeeded
                open_attempts.add((name, attempt))
            elif event["type"] in ("step_succeeded", "step_failed", "step_lost"):
                open_attempts.remove((name, attempt))
                if event["type"] == "step_succeeded":
                    succeeded.add(name)
        if execution.run != "cancelled":
            assert not open_attempts
        with_output = {n for n, s in execution.steps.items() if s.outputs}
        assert with_output <= succeeded, "an output without a success"
        await self._replay(run_id, plan, events)

    async def _replay(self, run_id: str, plan: ExecutionPlan, events: list[dict[str, Any]]) -> None:
        """The core has to reach the saved state from the saved events alone."""
        key = UUID(run_id)
        async with AsyncSession(self.database) as session:
            saved = await load_execution(session, key)
        execution = initial_execution(plan)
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
                case "step_started":
                    happened = StepStarted(name, attempt)
                case "step_succeeded":
                    happened = StepSucceeded(name, attempt, saved.steps[name].outputs)
                case "step_failed":
                    happened = StepFailed(name, attempt)
                case "step_lost":
                    happened = StepLost(name, attempt)
            decision = apply_event(plan, execution, happened)
            assert decision.ignored is None, f"{event} should not have been saved"
            execution = decision.execution
        assert execution == saved, "the events and the saved state contradict each other"

        # Every attempt ended the way its event says, and at most one was accepted.
        ends = {(e["node_id"], e["attempt"]): e["type"][5:] for e in events if e["node_id"]}
        attempts = await self.rows(
            "SELECT node_id, attempt, outcome FROM step_attempts WHERE run_id = :id", id=key
        )
        for name, attempt, outcome in attempts:
            end = ends.pop((name, attempt))
            assert outcome == {"started": "cancelled"}.get(end, end)
        assert not ends, "an event without an attempt"
        accepted = [name for name, _, outcome in attempts if outcome in ("succeeded", "failed")]
        assert len(accepted) == len(set(accepted))


def replacing(run: Any, *, kind: str = "pass_through") -> Handlers:
    return {**BUILTIN_HANDLERS, (f"core.{kind}", 1): run}


def give_effects(monkeypatch: MonkeyPatch) -> None:
    """Let the contract say that a node that passes its input through must not be repeated."""
    known = [BUILTIN_TYPES.latest(name) for name in BUILTIN_TYPES.names]
    types = [replace(t, repeatable=t.name != "core.pass_through") for t in known]
    monkeypatch.setattr("flowforge_engine.storage.BUILTIN_TYPES", NodeRegistry(types))


async def expire(runs: Runs) -> None:
    await runs.rows(
        "UPDATE step_attempts SET lease_expires_at = now() - interval '1 s' WHERE outcome IS NULL"
    )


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
