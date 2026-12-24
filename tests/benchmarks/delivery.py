"""Measures the way of a step through Redis: uv run python tests/benchmarks/delivery.py [SCENARIO]

Scenarios: limits, latency, duplicates, recovery. The engine is in this process, so that each part
of the way can be timed. load.py measures the engine from outside, and works for Phase 1 too, which
is how both can be compared. docs/benchmarks/phase-2a.md explains the results.
"""

import asyncio
import os
import statistics
import sys
import time
from collections import Counter, defaultdict
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any
from uuid import UUID

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "tests" / "integration"), str(ROOT / "tests" / "benchmarks")]

from conftest import ENVIRONMENT, Stack  # noqa: E402
from engine import shape  # noqa: E402
from engines import Runs, replacing  # noqa: E402
from helpers import published, start  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402
from redis.asyncio import Redis  # noqa: E402

from flowforge_api.config import ApiSettings  # noqa: E402
from flowforge_api.main import create_app  # noqa: E402
from flowforge_engine.config import EngineSettings  # noqa: E402
from flowforge_engine.dispatcher import Dispatcher  # noqa: E402
from flowforge_engine.handlers import BUILTIN_HANDLERS, Handlers, Task  # noqa: E402
from flowforge_engine.main import run_engine  # noqa: E402
from flowforge_engine.monitoring import Monitor  # noqa: E402
from flowforge_engine.stream import READ_SECONDS, TaskStream  # noqa: E402
from flowforge_engine.worker import Worker  # noqa: E402
from flowforge_shared.redis import create_redis, ping_redis  # noqa: E402

Key = tuple[UUID, str, int]


class Watch:
    """Notes when each message passes each part. Patches the engine, which has no hooks for it."""

    def __init__(self) -> None:
        self.times: dict[str, dict[Key, float]] = defaultdict(dict)
        self.parts: dict[str, list[float]] = defaultdict(list)
        self.monitors: set[Monitor] = set()  # Of the dispatcher and of the worker.
        self.backlog = 0
        self.reading = asyncio.Event()  # Without it messages stay in the stream.
        self.reading.set()
        self._patch()

    def _patch(self) -> None:
        submit, read, claim = TaskStream.submit, TaskStream.read, Worker.claim
        find, record, acknowledge = Dispatcher.find, Dispatcher.record, TaskStream.acknowledge

        async def timed[T](name: str, action: Awaitable[T]) -> T:
            started = time.perf_counter()
            result = await action
            self.parts[name].append(time.perf_counter() - started)
            return result

        async def timed_submit(this: TaskStream, messages: Any) -> Any:
            result = await timed("Sending to Redis, one command", submit(this, messages))
            self._note("sent", messages)
            self.backlog = max(self.backlog, await this._client.xlen(this.name))
            return result

        async def timed_read(this: TaskStream, count: int) -> Any:
            await self.reading.wait()
            result = await read(this, count)
            self._note("received", [d.message for d in result if d.message])
            return result

        async def timed_find(this: Dispatcher) -> Any:
            self.monitors.add(this.storage.monitor)
            return await timed("Looking for steps", find(this))

        async def timed_claim(this: Worker, message: Any) -> Any:
            self.monitors.add(this.storage.monitor)
            result = await timed("Claim", claim(this, message))
            if result:
                self._note("claimed", [message])
            return result

        TaskStream.submit = timed_submit  # type: ignore[method-assign]
        TaskStream.read = timed_read  # type: ignore[method-assign]
        Worker.claim = timed_claim  # type: ignore[method-assign]
        Dispatcher.find = timed_find  # type: ignore[method-assign]
        Dispatcher.record = lambda this, m: timed("Saving the time of sending", record(this, m))  # type: ignore[method-assign,assignment,return-value]
        TaskStream.acknowledge = lambda this, d: timed("Acknowledging", acknowledge(this, d))  # type: ignore[method-assign,assignment,return-value]

    def _note(self, what: str, messages: list[Any]) -> None:
        now = time.time()
        for message in messages:
            key = (message.run_id, message.node_id, message.attempt)
            self.times[what].setdefault(key, now)

    def reset(self) -> None:
        self.times.clear()
        self.parts.clear()
        self.monitors.clear()
        self.backlog = 0


def ms(values: list[float]) -> str:
    """Median, 95th and 99th percentile in milliseconds."""
    if len(values) < 2:
        return "-"
    parts = statistics.quantiles(values, n=100, method="inclusive")
    return " | ".join(f"{parts[i] * 1000:.1f}" for i in (49, 94, 98))


class Engine:
    def __init__(self, settings: EngineSettings, handlers: Handlers = BUILTIN_HANDLERS) -> None:
        self._stopping = asyncio.Event()
        self._engine = run_engine(settings, self._stopping, handlers)

    async def __aenter__(self) -> None:
        self._task = asyncio.create_task(self._engine)

    async def __aexit__(self, *_: object) -> None:
        self._stopping.set()
        await self._task


async def limits(runs: Runs, redis: Redis, watch: Watch) -> None:
    """F-17: how long a command takes when Redis is away, and how often it is tried."""
    connections = 0

    async def silent(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        nonlocal connections
        connections += 1
        await reader.read()
        writer.close()

    server = await asyncio.start_server(silent, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    print("| Command | Redis | Seconds | Connections |\n| --- | --- | --- | --- |")
    for name, target, blocking in (
        ("PING", "nothing listens", 0.0),
        ("PING", "accepts, never answers", 0.0),
        (f"XREADGROUP, {READ_SECONDS:g} s", "accepts, never answers", READ_SECONDS),
    ):
        settings = EngineSettings(redis_port=port if "accepts" in target else 1)
        connections = 0
        async with create_redis(settings, blocking_seconds=blocking) as client:
            started = time.perf_counter()
            try:
                if blocking:
                    await client.xreadgroup("g", "c", {"s": ">"}, block=int(blocking * 1000))
                else:
                    await ping_redis(client)
            except Exception as error:
                took = time.perf_counter() - started
                kind = type(error).__name__
                print(f"| {name} | {target}: {kind} | {took:.2f} | {connections} |")
    server.close()


async def latency(runs: Runs, redis: Redis, watch: Watch) -> None:
    for name, body, amount in (
        ("a chain of 300 steps", shape("linear", 300), 1),
        ("one run with 400 parallel steps", shape("fan-out", 400), 1),
        ("20 runs with 20 steps each", shape("linear", 20), 20),
    ):
        samples: dict[str, list[float]] = defaultdict(list)
        for _ in range(3):
            watch.reset()
            workflow_id = await published(runs.api, body)
            ids = [(await start(runs.api, workflow_id))["id"] for _ in range(amount)]
            async with Engine(EngineSettings()):
                for run_id in ids:
                    assert await runs.finish(run_id, seconds=120) == "succeeded"
            for part, values in watch.parts.items():
                samples[part] += values
            ready = await became_ready(runs, ids, body)
            for part, before, after in (
                ("Ready until sent", ready, watch.times["sent"]),
                ("Sent until received", watch.times["sent"], watch.times["received"]),
                ("Received until claimed", watch.times["received"], watch.times["claimed"]),
                ("Ready until claimed, everything", ready, watch.times["claimed"]),
            ):
                samples[part] += [
                    max(0, after[key] - before[key]) for key in before.keys() & after.keys()
                ]
        print(f"\n{name}, three times. Most messages in the stream: {watch.backlog}\n")
        print("| Part | Median ms | p95 | p99 |\n| --- | --- | --- | --- |")
        for part, values in sorted(samples.items()):
            print(f"| {part} | {ms(values)} |", flush=True)


async def became_ready(runs: Runs, ids: list[str], body: dict[str, Any]) -> dict[Key, float]:
    """When the last step before each one ended, by the clock of PostgreSQL on this computer."""
    ends: dict[tuple[UUID, str], float] = {}
    for run_id, node, ended in await runs.rows(
        "SELECT run_id, node_id, extract(epoch FROM finished_at) FROM step_attempts "
        "WHERE run_id = ANY(:ids)",
        ids=[UUID(i) for i in ids],
    ):
        ends[run_id, node] = float(ended)
    sources: dict[str, list[str]] = defaultdict(list)
    for connection in body["edges"]:
        sources[connection["target"]].append(connection["source"])
    return {
        (UUID(i), node, 1): max(ends[UUID(i), source] for source in before)
        for i in ids
        for node, before in sources.items()
    }


def slow(seconds: float) -> Handlers:
    def run(task: Task) -> dict[str, Any]:
        time.sleep(seconds)
        return {"main": task.inputs["main"]}

    return replacing(run)


async def duplicates(runs: Runs, redis: Redis, watch: Watch) -> None:
    """How often a step is sent more than once without any failure."""
    print("| Load | Steps | Sent | Sent again | Refused claims | Most in the stream |")
    print("|" + " --- |" * 6)
    for name, body, seconds, interval in (
        ("quick steps", shape("fan-out", 400), 0.0, 30.0),
        ("0.5 s steps, interval 30 s", shape("fan-out", 60), 0.5, 30.0),
        ("0.5 s steps, interval 1 s", shape("fan-out", 60), 0.5, 1.0),
    ):
        watch.reset()
        run_id = await runs.submit(body)
        async with Engine(EngineSettings(engine_reconcile_seconds=interval), slow(seconds)):
            assert await runs.finish(run_id, seconds=120) == "succeeded"
        counts = sum((Counter(monitor.summary()) for monitor in watch.monitors), Counter[str]())
        refused = sum(n for what, n in counts.items() if what.startswith("claim_refused"))
        print(
            f"| {name} | {counts['claim_accepted']} | {counts['message_sent.first']} | "
            f"{counts.get('message_sent.again', 0)} | {refused} | {watch.backlog} |",
            flush=True,
        )


async def unread(redis: Redis, stream: str) -> int:
    pending = await redis.xpending(stream, "workers")
    return int(await redis.xlen(stream)) - int(pending["pending"])


async def recovery(runs: Runs, redis: Redis, watch: Watch) -> None:
    """From the end of a failure to the next claim."""
    stream = EngineSettings().engine_stream

    async def flush() -> None:
        await redis.flushall()

    async def lose_entries() -> None:
        await redis.xtrim(stream, maxlen=0, approximate=False)

    async def lose_group() -> None:
        await redis.xgroup_destroy(stream, "workers")

    failures: tuple[tuple[str, Callable[[], Awaitable[None]], int, float], ...] = (
        ("Redis is emptied", flush, 10, 30),
        ("The consumer group is removed", lose_group, 10, 30),
        ("Only the messages are lost, interval 5 s", lose_entries, 5, 5),
    )
    print("| Failure | Times | Until the next claim: median s | Longest | Repeated attempts |")
    print("|" + " --- |" * 5)
    for name, fail, times, interval in failures:
        gaps = []
        run_id = await runs.submit(shape("linear", 3000))
        async with Engine(EngineSettings(engine_reconcile_seconds=interval)):
            await runs.wait_for_step(run_id, "s00002", "succeeded")
            for _ in range(times):
                # Only a message that nobody has received can be lost.
                watch.reading.clear()
                while await unread(redis, stream) != 1:  # noqa: ASYNC110
                    await asyncio.sleep(0.01)
                known = len(watch.times["claimed"])
                await fail()
                begun = time.perf_counter()
                watch.reading.set()
                while len(watch.times["claimed"]) == known:  # noqa: ASYNC110
                    await asyncio.sleep(0.001)
                gaps.append(time.perf_counter() - begun)
                await asyncio.sleep(0.2)
        ((repeated,),) = await runs.rows(
            "SELECT count(*) FROM step_attempts WHERE run_id = :id AND attempt > 1",
            id=UUID(run_id),
        )
        await runs.api.post(f"/runs/{run_id}/cancel")
        median, longest = statistics.median(gaps), max(gaps)
        print(f"| {name} | {times} | {median:.3f} | {longest:.3f} | {repeated} |", flush=True)


SCENARIOS = {f.__name__: f for f in (limits, latency, duplicates, recovery)}


async def run(names: list[str]) -> None:
    app = create_app(ApiSettings())
    watch = Watch()
    async with (
        app.router.lifespan_context(app),
        AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test/api/v1", timeout=60
        ) as http,
    ):
        runs = Runs(http, app.state.engine)
        for name in names:
            print(f"\n### {name}\n", flush=True)
            await SCENARIOS[name](runs, app.state.redis, watch)


if __name__ == "__main__":
    os.environ.update(ENVIRONMENT)
    stack = Stack()
    stack.compose("down", "--volumes")
    try:
        stack.compose("up", "--build", "--wait", "api")
        stack.compose("stop", "api")
        asyncio.run(run(sys.argv[1:] or list(SCENARIOS)))
    finally:
        stack.compose("down", "--volumes")
