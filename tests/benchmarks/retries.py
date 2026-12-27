"""Measures what many waiting steps cost, and how soon they go on.

    uv run python tests/benchmarks/retries.py [SCENARIOS...]

Scenarios: waiting, waking, cancelling, latency, storm, long_storm, crowd. The nodes of nodes.py
fail once, really. All other runs are copies of that one, with every row. In the last four, the
engine consists of real processes, which are started with --engine and also note how long each
transaction took. docs/benchmarks/phase-2c2.md and phase-2c5.md explain the results.
"""

import asyncio
import atexit
import contextlib
import json
import os
import statistics
import subprocess
import sys
import tempfile
import time
from collections import Counter, defaultdict
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from itertools import pairwise
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "tests" / "integration"), str(ROOT / "tests" / "benchmarks")]

import engines  # noqa: E402
import load  # noqa: E402
from conftest import ENVIRONMENT, Stack  # noqa: E402
from engines import Parts, Runs, chain, copy_run, node, workflow  # noqa: E402
from helpers import published, start  # noqa: E402
from nodes import TYPES, Outside, call  # noqa: E402
from redis.asyncio import Redis  # noqa: E402
from sqlalchemy import Engine, event, text  # noqa: E402

import flowforge_api.runs as api_runs  # noqa: E402
import flowforge_api.workflows as api_workflows  # noqa: E402
from flowforge_core.builtin import BUILTIN_TYPES  # noqa: E402
from flowforge_core.contracts import NodeRegistry  # noqa: E402
from flowforge_core.definition import MAX_NODES  # noqa: E402
from flowforge_engine import storage  # noqa: E402
from flowforge_engine.config import EngineSettings  # noqa: E402
from flowforge_engine.handlers import BUILTIN_HANDLERS, Task  # noqa: E402
from flowforge_engine.main import run_until_signal  # noqa: E402
from flowforge_engine.orchestrator import DUE  # noqa: E402
from flowforge_shared.database import create_engine  # noqa: E402
from flowforge_shared.logging import configure_logging  # noqa: E402

KNOWN = NodeRegistry([*map(BUILTIN_TYPES.latest, BUILTIN_TYPES.names), *TYPES])
LATER = "UPDATE steps SET retry_at = {} WHERE state = 'waiting'"
READY = "SELECT count(*) FROM steps WHERE state = 'ready'"
STREAM = "flowforge:steps"
MOST = MAX_NODES - 1  # Besides the start.


class Transactions:
    """How long each transaction of this process took, from its first statement to its end."""

    def __init__(self) -> None:
        self.ms: dict[str, list[float]] = defaultdict(list)
        self._begun: dict[int, tuple[float, str]] = {}
        event.listen(Engine, "before_cursor_execute", self._before)
        for name in ("commit", "rollback"):
            event.listen(Engine, name, self._end)

    def clear(self) -> None:
        """Forget everything, also what has begun: without a transaction, nothing ends it."""
        self.ms.clear()
        self._begun.clear()

    def _before(self, connection: Any, _: Any, statement: str, *__: Any) -> None:
        begun, kind = self._begun.get(id(connection), (time.perf_counter(), "other"))
        if "'step_retry_due'" in statement:
            kind = "waking"
        self._begun[id(connection)] = begun, kind

    def _end(self, connection: Any) -> None:
        if id(connection) in self._begun:
            begun, kind = self._begun.pop(id(connection))
            self.ms[kind].append((time.perf_counter() - begun) * 1000)


def shown(values: list[float], digits: int = 1) -> str:
    """Median, 95th and 99th percentile, and the longest."""
    if len(values) < 2:
        return " / ".join(f"{value:.{digits}f}" for value in values) or "-"
    parts = statistics.quantiles(values, n=100, method="inclusive")
    return " / ".join(f"{v:.{digits}f}" for v in (*(parts[i] for i in (49, 94, 98)), max(values)))


async def times(action: Callable[[], Awaitable[Any]], number: int = 300) -> str:
    taken = []
    for _ in range(number + 5):
        begun = time.perf_counter()
        await action()
        taken.append((time.perf_counter() - begun) * 1000)
    return shown(taken[5:]) + " ms"  # The first ones open connections and prepare statements.


@asynccontextmanager
async def parts_of_engine(**limits: int) -> AsyncIterator[Parts]:
    settings = EngineSettings().model_copy(update=limits)
    database = create_engine(settings, "flowforge-orchestrator")
    parts = Parts(database, settings, {**BUILTIN_HANDLERS, **outside().handlers()})
    try:
        yield parts
    finally:
        await parts.close()
        await database.dispose()


def outside() -> Outside:
    return Outside(Path(os.environ["OUTSIDE_FILE"]))


async def waiting_runs(runs: Runs, number: int, *, steps: int = 1, after: int = 0) -> None:
    """Runs whose steps have failed once and wait. A policy that allows a delay of a day."""
    policy = {"max_retries": 3, "initial_delay_seconds": 3600, "max_delay_seconds": 3600}
    names = [f"s{index:05}" for index in range(steps)]
    later = [f"z{index}" for index in range(after)]
    body = workflow(
        *(call(name, "rate_limited", **policy) for name in names),
        *map(node, later),
        edges=[f"start {name}" for name in names]
        + [f"{a} {b}" for a, b in pairwise([names[0], *later])],
        limits={"deadline_seconds": 86_400},
    )
    run_id = await runs.submit(body)
    async with parts_of_engine() as parts:
        await parts.orchestrator.work()
        for _ in range(2):  # The start and one other. That one fails.
            claim = await parts.claim()
            await parts.worker._handle(claim)
    # The other steps of the same run fail like the first, without a second each hundred.
    await runs.rows(
        "INSERT INTO step_attempts SELECT copy.* FROM step_attempts one, steps, LATERAL "
        "jsonb_populate_record(one, jsonb_build_object('node_id', steps.node_id)) copy "
        "WHERE one.error_code IS NOT NULL AND steps.state = 'ready' AND steps.run_id = one.run_id"
    )
    await runs.rows(
        "UPDATE steps SET state = 'waiting', attempt = 1, retries = 1, retry_at = one.retry_at "
        "FROM steps one WHERE one.state = 'waiting' AND steps.state = 'ready'"
    )
    await runs.rows("UPDATE runs SET parked = true")
    for begin in range(1, number, 10_000):
        await copy_run(runs, run_id, min(10_000, number - begin))
    # Copies have the same age, and real runs don't. The dispatcher looks at them in this order.
    await runs.rows("UPDATE runs SET claimed_at = claimed_at - interval '1 hour' * random()")
    await tidy(runs)
    found = await runs.rows(
        "SELECT count(*), count(DISTINCT run_id) FROM steps WHERE state='waiting'"
    )
    assert found == [(number * steps, number)]


async def tidy(runs: Runs) -> None:
    """What PostgreSQL does by itself sooner or later. Without it, the times depend on when."""
    database = runs.database.execution_options(isolation_level="AUTOCOMMIT")
    async with database.connect() as connection:
        for table in ("runs", "steps", "step_attempts", "run_events"):
            await connection.exec_driver_sql(f"VACUUM ANALYZE {table}")


async def waiting(runs: Runs) -> None:
    for number in (0, 100_000):
        if number:
            await waiting_runs(runs, number)
            await runs.rows(LATER.format("now() + interval '1 hour' * (1 + random())"))
            await tidy(runs)
        async with parts_of_engine() as parts:
            orchestrator = parts.orchestrator
            begun = time.perf_counter()
            assert not await orchestrator.check_next_run()
            took = (time.perf_counter() - begun) * 1000
            for name, action in {
                "looking for due steps": orchestrator.wake_due_steps,
                "looking for a deadline": orchestrator.expire_next_run,
                "a pass of the dispatcher": parts.dispatcher.find,
                "looking for a run to start": orchestrator.start_next_run,
                "GET /operations": lambda: runs.api.get("/operations"),
            }.items():
                print(f"waiting {number:,}: {name}: {await times(action)}", flush=True)
            print(f"waiting {number:,}: checking the flag after a start: {took:.0f} ms")
            print(f"waiting {number:,}: only the search for due steps: {await search(runs)} ms")


async def search(runs: Runs) -> str:
    """What PostgreSQL itself measures, without the ways to it and the transaction."""
    taken = []
    async with runs.database.connect() as connection:
        for _ in range(105):
            explained = text(f"EXPLAIN (ANALYZE, FORMAT JSON) {DUE.text}")
            values = {"others": [], "limit": 100}
            ((plan,),) = (await connection.execute(explained, values)).all()
            taken.append(plan[0]["Execution Time"])
    return shown(taken[5:], 3)


async def waking(runs: Runs) -> None:
    watch = Transactions()
    for number, steps in ((10_000, 1), (100, 100), (1, MOST)):
        await empty(runs)
        await waiting_runs(runs, number, steps=steps)
        await runs.rows(LATER.format("now()"))
        await tidy(runs)
        # With the usual limit, only 1,000 runs would be woken.
        async with parts_of_engine(engine_max_active_runs=10_000) as parts:
            watch.ms.clear()
            begun = time.perf_counter()
            while await parts.orchestrator.wake_due_steps():
                pass
            took = time.perf_counter() - begun
        assert await runs.rows(READY) == [(number * steps,)]
        print(
            f"waking {number:,} runs with {steps:,} due steps each: {took:.2f} s, "
            f"{len(watch.ms['waking'])} transactions of {shown(watch.ms['waking'])} ms",
            flush=True,
        )


async def cancelling(runs: Runs) -> None:
    taken = []
    for _ in range(5):
        await empty(runs)
        await waiting_runs(runs, 1, steps=MOST)
        ((run_id,),) = await runs.rows("SELECT id FROM runs")
        begun = time.perf_counter()
        assert (await runs.api.post(f"/runs/{run_id}/cancel")).status_code == 200
        taken.append((time.perf_counter() - begun) * 1000)
        assert await runs.rows("SELECT count(*) FROM steps WHERE state = 'waiting'") == [(0,)]
    print(f"cancelling a run with {MOST:,} waiting steps: {shown(taken, 0)} ms", flush=True)


async def empty(runs: Runs) -> None:
    await runs.rows("TRUNCATE runs CASCADE")


class Processes:
    """The engine, as it runs in production, and what its processes noted."""

    def __init__(self, workers: int) -> None:
        self.folder = Path(tempfile.mkdtemp())
        self.engines = [
            load.Engine(self._spawn(role, number))  # type: ignore[arg-type]
            for number, role in enumerate(["orchestrator", *["worker"] * workers])
        ]

    def _spawn(self, role: str, number: int) -> subprocess.Popen[bytes]:
        environment = {
            **os.environ,
            "ENGINE_ROLE": role,
            "WATCH_FILE": str(self.folder / f"{number}-{role}.json"),
        }
        return subprocess.Popen([sys.executable, __file__, "--engine"], env=environment)

    async def ready(self) -> None:
        while min(engine.cpu() for engine in self.engines) < 0.3:  # noqa: ASYNC110
            await asyncio.sleep(0.2)
        await asyncio.sleep(3)

    async def stop(self) -> dict[str, list[float]]:
        for engine in self.engines:
            engine.process.terminate()
        for engine in self.engines:
            await asyncio.to_thread(engine.process.wait)
        found = defaultdict(list)
        for path in sorted(self.folder.iterdir()):
            for kind, ms in json.loads(path.read_text()).items():
                found[f"{path.stem.split('-')[1]}, {kind}"] += ms
        return found


async def due(runs: Runs, moment: str) -> None:
    """Remember when each step is due, because the step itself forgets it."""
    await runs.rows(LATER.format(moment))
    await runs.rows("DROP TABLE IF EXISTS benchmark_due")
    await runs.rows(
        "CREATE TABLE benchmark_due AS SELECT run_id, node_id, retry_at FROM steps "
        "WHERE state = 'waiting'"
    )
    await tidy(runs)


async def after_due(runs: Runs, column: str) -> list[float]:
    rows = await runs.rows(
        f"SELECT extract(epoch FROM {column} - d.retry_at)::float FROM benchmark_due d "  # noqa: S608
        "JOIN steps s USING (run_id, node_id) JOIN step_attempts a USING (run_id, node_id) "
        "WHERE a.attempt = 2"
    )
    return [row[0] for row in rows]


async def check(runs: Runs, number: int) -> None:
    """Whatever the speed: each run ended well, and each second attempt was executed once."""
    query = "SELECT state, count(*) FROM runs JOIN benchmark_due ON run_id = id GROUP BY 1"
    assert await runs.rows(query) == [("succeeded", number)]
    query = "SELECT attempt, outcome, count(*) FROM step_attempts JOIN benchmark_due "
    query += "USING (run_id, node_id) GROUP BY 1, 2 ORDER BY 1"
    expected = [(1, "retry_scheduled", number), (2, "succeeded", number)]
    assert await runs.rows(query) == expected
    assert Counter(outside().starts.values()) == {1: number}


async def latency(runs: Runs) -> None:
    number = 1500
    await waiting_runs(runs, number)
    processes = Processes(2)
    await processes.ready()
    await due(runs, "now() + interval '2 seconds' + interval '30 seconds' * random()")
    outside().path.unlink()
    await load.ended(runs, [str(id_) for (id_,) in await runs.rows("SELECT id FROM runs")])
    transactions = await processes.stop()
    await check(runs, number)
    for name, column in {"ready": "s.ready_at", "started": "a.started_at"}.items():
        values = [value * 1000 for value in await after_due(runs, column)]
        print(f"latency, 50 due steps per second: from due to {name}: {shown(values)} ms")
    print(f"latency: {shown(transactions['orchestrator, waking'])} ms for each waking", flush=True)


async def storm(runs: Runs, number: int = 10_000, after: int = 0) -> None:
    name = "long storm" if after else "storm"
    await waiting_runs(runs, number, after=after)
    processes = Processes(4)
    await processes.ready()
    redis = Redis(port=int(os.environ["REDIS_PORT"]), password=os.environ["REDIS_PASSWORD"])
    small = await published(runs.api, chain(1))
    await due(runs, "now() + interval '5 seconds'")
    outside().path.unlink()
    query = "SELECT extract(epoch FROM min(retry_at))::float FROM benchmark_due"
    ((moment,),) = await runs.rows(query)
    unread, besides = [], []

    async def watch() -> None:
        while True:
            async with redis.pipeline() as both:
                sent, pending = await both.xlen(STREAM).xpending(STREAM, "workers").execute()
            unread.append(sent - pending["pending"])
            await asyncio.sleep(0.02)

    async def submit() -> None:
        while True:
            await asyncio.sleep(2)
            besides.append((await start(runs.api, small))["id"])

    tasks = [asyncio.create_task(watch())]
    await asyncio.sleep(max(0, moment - time.time()))
    tasks.append(asyncio.create_task(submit()))
    busy = "SELECT count(*) FROM runs JOIN benchmark_due ON run_id = id WHERE finished_at IS NULL"
    while await runs.rows(busy) != [(0,)]:
        await asyncio.sleep(0.5)
        for task in tasks:
            if task.done():
                task.result()
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    await load.ended(runs, besides)
    transactions = await processes.stop()
    await redis.aclose()
    await check(runs, number)
    ready = await after_due(runs, "s.ready_at")
    done = await after_due(runs, "a.finished_at")
    print(f"{name}: {number:,} runs, ready after {max(ready):.1f} s, tried by {max(done):.1f} s")
    query = "SELECT extract(epoch FROM max(r.finished_at) - min(d.retry_at))::float "
    query += "FROM benchmark_due d JOIN runs r ON r.id = d.run_id"
    print(f"{name}: all of these runs ended after {(await runs.rows(query))[0][0]:.1f} s")
    print(
        f"{name}: at most {max(unread)} messages wait in Redis, usually {statistics.median(unread)}"
    )
    for kind, ms in transactions.items():
        long = sum(value > 100 for value in ms)
        print(
            f"{name}: {len(ms):,} transactions ({kind}): {shown(ms)} ms, {long} longer than 100 ms"
        )
    query = "SELECT extract(epoch FROM finished_at - created_at)::float FROM runs "
    query += "WHERE id = ANY(:ids)"
    took = await load.seconds(runs, query, besides)
    print(f"{name}: {len(took)} small runs beside it took {shown(took, 2)} s", flush=True)


async def long_storm(runs: Runs) -> None:
    """Each run has four more steps after its retry."""
    await storm(runs, 3_000, after=4)


async def crowd(runs: Runs) -> None:
    """A thousand retries become due while 6,000 new runs wait to start."""
    await waiting_runs(runs, 1_000)
    new = (await start(runs.api, await published(runs.api, chain(1))))["id"]
    await copy_run(runs, new, 5_999)
    await due(runs, "now() + interval '8 seconds'")
    outside().path.unlink()
    processes = Processes(4)
    busy = "SELECT count(*) FROM runs WHERE finished_at IS NULL"
    while await runs.rows(busy) != [(0,)]:  # noqa: ASYNC110 - it is in the database
        await asyncio.sleep(0.5)
    await processes.stop()
    await check(runs, 1_000)
    print(f"crowd: a due retry has ended after {shown(await after_due(runs, 'a.finished_at'))} s")
    query = "SELECT extract(epoch FROM max(finished_at) - min(started_at))::float FROM runs "
    query += "WHERE id NOT IN (SELECT run_id FROM benchmark_due)"
    ((took,),) = await runs.rows(query)
    print(f"crowd: all new runs together: {took:.1f} s")
    for name, condition in {"new run": "NOT IN", "retried run": "IN"}.items():
        ended = f"id {condition} (SELECT run_id FROM benchmark_due)"  # noqa: S608
        query = f"""
            SELECT extract(epoch FROM max(pause))::float FROM (
                SELECT finished_at - lag(finished_at) OVER (ORDER BY finished_at) AS pause
                FROM runs WHERE {ended}
            ) AS pauses
        """  # noqa: S608
        ((longest,),) = await runs.rows(query)
        print(f"crowd: longest time without the end of a {name}: {longest:.1f} s", flush=True)


def handler(path: Path) -> Callable[[Task], dict[str, Any]]:
    """Notes that it was started, and succeeds. The first attempt, which failed, wasn't here."""

    def run(task: Task) -> dict[str, Any]:
        with path.open("a") as file:
            file.write(f"worker {task.operation}\n")
        return {"main": None}

    return run


def run_engine() -> None:
    settings = EngineSettings()
    configure_logging("ERROR")
    watch = Transactions()
    atexit.register(lambda: Path(os.environ["WATCH_FILE"]).write_text(json.dumps(watch.ms)))
    handlers = {**BUILTIN_HANDLERS, ("test.call", 1): handler(outside().path)}
    asyncio.run(run_until_signal(settings, handlers))


SCENARIOS = {
    f.__name__: f for f in (waiting, waking, cancelling, latency, storm, long_storm, crowd)
}

if __name__ == "__main__":
    for module in (engines, api_runs, api_workflows, storage):
        vars(module)["BUILTIN_TYPES"] = KNOWN
    if sys.argv[1:] == ["--engine"]:
        run_engine()
        sys.exit()
    folder = tempfile.mkdtemp()
    os.environ.update(
        ENVIRONMENT
        | {"API_RETRIES_ENABLED": "true", "LOG_LEVEL": "ERROR"}
        | {"OUTSIDE_FILE": f"{folder}/outside"}
    )
    load.SCENARIOS |= SCENARIOS
    stack = Stack()
    stack.compose("down", "--volumes")
    try:
        stack.compose("up", "--build", "--wait", "api")
        stack.compose("stop", "api")  # Only its migrations were needed.
        with contextlib.suppress(KeyboardInterrupt):
            asyncio.run(load.run(sys.argv[1:] or list(SCENARIOS)))
    finally:
        stack.compose("down", "--volumes")
