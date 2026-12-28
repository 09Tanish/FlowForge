"""Measures the engine under load: uv run python tests/benchmarks/load.py [SCENARIOS...]

Scenarios: idle, together, processes, mixed, cancel, restarts, large. The engine is a process of its
own, and is only watched from outside: its CPU time and memory by Linux, everything else by
PostgreSQL. It needs the containers of the integration tests, which it starts and removes.
docs/benchmarks/phase-1-load.md explains the results.
"""

import asyncio
import contextlib
import os
import signal
import statistics
import sys
import time
from collections import Counter
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from uuid import UUID

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "tests" / "integration"), str(ROOT / "tests" / "benchmarks")]

from conftest import ENVIRONMENT, Stack  # noqa: E402
from engine import shape  # noqa: E402
from engines import Runs, node, workflow  # noqa: E402
from helpers import published, start  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402
from sqlalchemy import event, text  # noqa: E402

from flowforge_api.config import ApiSettings  # noqa: E402
from flowforge_api.main import create_app  # noqa: E402
from flowforge_engine.config import EngineSettings  # noqa: E402

HAS_ROLES = "engine_role" in EngineSettings.model_fields  # Since Phase 2B.
TICKS = os.sysconf("SC_CLK_TCK")
WATCHED = """
    SELECT count(*), count(*) FILTER (WHERE wait_event_type = 'Lock'),
        count(*) FILTER (WHERE state <> 'idle')
    FROM pg_stat_activity
    WHERE datname = current_database() AND application_name <> 'benchmark'
"""


class Engine:
    """One engine process, and what it needs."""

    def __init__(self, process: asyncio.subprocess.Process) -> None:
        self.process = process
        self.samples: list[tuple[int, int, int]] = []

    def cpu(self) -> float:
        fields = Path(f"/proc/{self.process.pid}/stat").read_text().rsplit(")", 1)[1].split()
        return (int(fields[11]) + int(fields[12])) / TICKS

    def memory(self) -> int:
        """The peak in MiB."""
        status = Path(f"/proc/{self.process.pid}/status").read_text()
        return int(status.split("VmHWM:")[1].split()[0]) // 1024

    async def watch(self, runs: Runs) -> None:
        while True:
            self.samples += await runs.rows(WATCHED)  # type: ignore[arg-type]
            await asyncio.sleep(0.02)

    def connections(self) -> str:
        if not self.samples:
            return "-"
        most = max(sample[0] for sample in self.samples)
        waiting = sum(sample[1] for sample in self.samples) / len(self.samples)
        active = sum(sample[2] for sample in self.samples) / len(self.samples)
        return f"{most} open, {active:.1f} in use, {waiting:.2f} waiting for a lock"


async def spawn(**settings: object) -> asyncio.subprocess.Process:
    values = {name.upper(): str(value) for name, value in settings.items()}
    environment = {**os.environ, "LOG_LEVEL": "ERROR", **values}
    return await asyncio.create_subprocess_exec(
        sys.executable, "-m", "flowforge_engine", env=environment
    )


@asynccontextmanager
async def engine(runs: Runs, **settings: object) -> AsyncIterator[Engine]:
    running = Engine(await spawn(**settings))
    watching = asyncio.create_task(running.watch(runs))
    try:
        yield running
    finally:
        watching.cancel()
        running.process.terminate()
        await running.process.wait()


def summary(values: list[float]) -> str:
    """Median, 95th and 99th percentile in milliseconds."""
    parts = statistics.quantiles(values, n=100, method="inclusive")
    return " / ".join(f"{parts[i] * 1000:.0f}" for i in (49, 94, 98))


async def seconds(runs: Runs, query: str, ids: list[str]) -> list[float]:
    rows = await runs.rows(query, ids=[UUID(run_id) for run_id in ids])
    return [float(value) for (value,) in rows]


async def durations(runs: Runs, ids: list[str]) -> list[float]:
    """From creating the runs to their ends."""
    return await seconds(
        runs,
        "SELECT extract(epoch FROM finished_at - created_at) FROM runs WHERE id = ANY(:ids)",
        ids,
    )


async def step_times(runs: Runs, ids: list[str]) -> list[float]:
    """From claiming a step to its saved result."""
    query = "SELECT extract(epoch FROM finished_at - started_at) FROM step_attempts"
    return await seconds(runs, query + " WHERE run_id = ANY(:ids) AND outcome = 'succeeded'", ids)


async def ended(runs: Runs, ids: list[str]) -> None:
    query = "SELECT count(*) FROM runs WHERE id = ANY(:ids) AND finished_at IS NULL"
    keys = [UUID(run_id) for run_id in ids]
    while await runs.rows(query, ids=keys) != [(0,)]:  # noqa: ASYNC110 - it is in the database
        await asyncio.sleep(0.1)


async def idle(runs: Runs) -> None:
    """What it costs to wait for work, for each process."""
    count = "SELECT xact_commit FROM pg_stat_database WHERE datname = current_database()"
    for workers in (1, 4) if HAS_ROLES else (0,):
        roles = ["orchestrator", *["worker"] * workers] if HAS_ROLES else ["all"]
        engines = [Engine(await spawn(engine_role=role)) for role in roles]
        await asyncio.sleep(3)
        cpu = [one.cpu() for one in engines]
        ((before,),) = await runs.rows(count)
        await asyncio.sleep(20)
        ((after,),) = await runs.rows(count)
        shown = ", ".join(
            f"{role} {(one.cpu() - used) / 20:.1%} CPU and {one.memory()} MiB"
            for role, one, used in zip(roles, engines, cpu, strict=True)
        )
        print(f"idle: {(after - before) / 20:.1f} transactions per second, {shown}", flush=True)
        for one in engines:
            one.process.terminate()
            await one.process.wait()


async def together(runs: Runs) -> None:
    """The same 1,000 steps in one run or in many, and with more places."""
    print(
        "| Runs x steps | Places | Seconds | Steps per second | Step ms, median / p95 / p99 |"
        " CPU | MiB | Connections |\n|" + " --- |" * 8
    )
    for amount, size, places in ((1, 1000, 4), (20, 50, 4), (20, 50, 16), (20, 50, 64)):
        workflow_id = await published(runs.api, shape("fan-out", size))
        ids = [(await start(runs.api, workflow_id))["id"] for _ in range(amount)]
        async with engine(runs, engine_concurrency=places) as running:
            begun = time.perf_counter()
            while not await runs.rows(
                "SELECT 1 FROM step_attempts WHERE run_id = ANY(:ids) LIMIT 1",
                ids=[UUID(i) for i in ids],
            ):
                begun = time.perf_counter()
                await asyncio.sleep(0.01)
            cpu = running.cpu()
            await ended(runs, ids)
            took = time.perf_counter() - begun
            print(
                f"| {amount} x {size} | {places} | {took:.1f} | {amount * size / took:.0f} | "
                f"{summary(await step_times(runs, ids))} | {(running.cpu() - cpu) / took:.0%} | "
                f"{running.memory()} | {running.connections()} |",
                flush=True,
            )


async def processes(runs: Runs) -> None:
    """Several engines with both roles each. scaling.py measures separate workers."""
    for amount, size in ((40, 50), (1, 2000)):
        for number in (1, 2, 4):
            workflow_id = await published(runs.api, shape("fan-out", size))
            ids = [(await start(runs.api, workflow_id))["id"] for _ in range(amount)]
            engines = [Engine(await spawn()) for _ in range(number)]
            watching = asyncio.create_task(engines[0].watch(runs))
            await ended(runs, ids)
            watching.cancel()
            for one in engines:
                one.process.terminate()
                await one.process.wait()
            ((took,),) = await runs.rows(
                "SELECT extract(epoch FROM max(finished_at) - min(started_at)) FROM runs "
                "WHERE id = ANY(:ids)",
                ids=[UUID(run_id) for run_id in ids],
            )
            print(
                f"processes: {number}, {amount} x {size} steps: "
                f"{amount * size / float(took):.0f} steps per second, {engines[0].connections()}",
                flush=True,
            )


async def mixed(runs: Runs) -> None:
    """Small runs that arrive while a large one is executed."""
    small = await published(runs.api, shape("linear", 5))
    for kind in (None, "linear", "fan-out"):
        async with engine(runs):
            large = await runs.submit(shape(kind, 3000)) if kind else None
            if large:
                await runs.wait(lambda run=large: started(runs, run))
            ids = []
            for _ in range(12):
                ids.append((await start(runs.api, small))["id"])
                await asyncio.sleep(0.4)
            await ended(runs, ids)
            took = await durations(runs, ids)
            name = f"beside a {kind} run of 3,000 steps" if kind else "alone"
            print(f"mixed: 5 steps {name}: {summary(took)} ms", flush=True)
            if large:
                assert not await runs.has_ended(large)
                await runs.api.post(f"/runs/{large}/cancel")


async def started(runs: Runs, run_id: str) -> bool:
    return (await runs.read(run_id))["step_counts"].get("succeeded", 0) > 20


async def cancel(runs: Runs) -> None:
    for size in (100, 1000, 10_000):
        workflow_id = await published(runs.api, shape("fan-out", size))
        ids = [(await start(runs.api, workflow_id))["id"] for _ in range(3)]
        async with engine(runs):
            first = []
            for run_id in ids:
                await runs.wait(lambda run_id=run_id: started(runs, run_id), 60)
                begun = time.perf_counter()
                assert (await runs.api.post(f"/runs/{run_id}/cancel")).status_code == 200
                first.append(time.perf_counter() - begun)
            begun = time.perf_counter()
            answers = await asyncio.gather(
                *(runs.api.post(f"/runs/{ids[0]}/cancel") for _ in range(50))
            )
            took = time.perf_counter() - begun
        codes = Counter(answer.status_code for answer in answers)
        shown = " / ".join(f"{value * 1000:.0f}" for value in sorted(first))
        print(f"cancel {size:,} steps: {shown} ms. Again, 50 at once: {took:.2f} s, {dict(codes)}")


async def restarts(runs: Runs) -> None:
    run_id = await runs.submit(shape("linear", 200))
    key = UUID(run_id)
    gaps = []
    process = await spawn(engine_lease_seconds=2)
    count = "SELECT count(*) FROM step_attempts WHERE run_id = :id AND outcome = 'succeeded'"
    for _ in range(5):
        ((done,),) = await runs.rows(count, id=key)
        while (await runs.rows(count, id=key))[0][0] < done + 20:  # noqa: ASYNC110
            await asyncio.sleep(0.02)
        process.send_signal(signal.SIGKILL)
        await process.wait()
        ((done,),) = await runs.rows(count, id=key)
        begun = time.perf_counter()
        process = await spawn(engine_lease_seconds=2)
        while await runs.rows(count, id=key) == [(done,)]:  # noqa: ASYNC110
            await asyncio.sleep(0.02)
        gaps.append(time.perf_counter() - begun)
    await ended(runs, [run_id])
    process.terminate()
    await process.wait()
    outcomes = await runs.rows(
        "SELECT outcome, count(*) FROM step_attempts WHERE run_id = :id GROUP BY 1 ORDER BY 1",
        id=key,
    )
    assert await runs.finish(run_id) == "succeeded"
    shown = ", ".join(f"{gap:.1f}" for gap in gaps)
    print(f"restarts: five kills, lease 2 s. Until the next result: {shown} s. {dict(outcomes)}")  # type: ignore[arg-type]


async def large(runs: Runs) -> None:
    names = [f"s{i}" for i in range(20)]
    chain = workflow(
        *map(node, names),
        edges=[f"{a} {b}" for a, b in zip(["start", *names], names, strict=False)],
    )
    ways = [f"w{i}" for i in range(10)]
    joined = workflow(
        *map(node, ways),
        node("join", "merge"),
        edges=[*(f"start {way}" for way in ways), *(f"{way} join" for way in ways)],
    )
    for name, body, size in (
        ("tiny", chain, 10),
        ("chain", chain, 1_000_000),
        ("join", joined, 100_000),
    ):
        workflow_id = await published(runs.api, body)
        ids = [
            (await start(runs.api, workflow_id, input={"text": "x" * size}))["id"] for _ in range(4)
        ]
        async with engine(runs) as running:
            await ended(runs, ids)
            print(
                f"large: 4 runs, {name}, {size:,} bytes for each step: "
                f"step {summary(await step_times(runs, ids))} ms, {running.memory()} MiB"
            )
        assert {(await runs.read(run_id))["state"] for run_id in ids} == {"succeeded"}


SCENARIOS = {f.__name__: f for f in (idle, together, processes, mixed, cancel, restarts, large)}


async def run(names: list[str]) -> None:
    app = create_app(ApiSettings())
    async with (
        app.router.lifespan_context(app),
        AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test/api/v1", timeout=60
        ) as http,
    ):
        runs = Runs(http, app.state.engine)

        def introduce(connection: Any, _: object) -> None:
            connection.cursor().execute("SET application_name = 'benchmark'")
            connection.commit()  # It belongs to nobody's transaction.

        event.listen(app.state.engine.sync_engine, "connect", introduce)
        for name in names:
            async with app.state.engine.begin() as connection:
                await connection.execute(text("TRUNCATE runs CASCADE"))
            await SCENARIOS[name](runs)
            sys.stdout.flush()


if __name__ == "__main__":
    os.environ.update(ENVIRONMENT)
    stack = Stack()
    stack.compose("down", "--volumes")
    try:
        stack.compose("up", "--build", "--wait", "api")
        stack.compose("stop", "api")  # Only its migrations were needed.
        with contextlib.suppress(KeyboardInterrupt):
            asyncio.run(run(sys.argv[1:] or list(SCENARIOS)))
    finally:
        stack.compose("down", "--volumes")
