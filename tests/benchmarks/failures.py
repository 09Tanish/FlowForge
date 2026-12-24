"""Measures how long steps wait when something ends.

    uv run python tests/benchmarks/failures.py [SCENARIOS...]

Scenarios: worker, workers, standby, restart, frozen, postgres, redis. One orchestrator and four
workers execute chains of steps that take 0.1 seconds. Everything has its default settings, so a
lease lasts 30 seconds. All times come from the clock of PostgreSQL. docs/benchmarks/phase-2b.md
has the results.
"""

import asyncio
import os
import signal
import statistics
import sys
import tempfile
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from subprocess import Popen
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "tests" / "benchmarks"), str(ROOT / "tests" / "integration")]

import load  # noqa: E402
from conftest import ENVIRONMENT, Stack  # noqa: E402
from engine import shape  # noqa: E402
from engines import Runs  # noqa: E402
from helpers import published, start  # noqa: E402
from redis.asyncio import Redis  # noqa: E402
from scaling import spawn  # noqa: E402

TIMES = 3
SINCE = """
    SELECT
        (SELECT min(dispatched_at) FROM steps WHERE dispatched_at > :since),
        (SELECT min(started_at) FROM step_attempts WHERE started_at > :since),
        (SELECT max(started_at) FROM step_attempts WHERE attempt = 2 AND started_at > :since),
        (SELECT count(*) FROM step_attempts WHERE outcome = 'lost' AND finished_at > :since)
"""
SPEED = """
    SELECT count(*) / 5.0 FROM step_attempts, CAST(:since AS timestamptz) AS since
    WHERE finished_at BETWEEN since AND since + interval '5 s'
"""


class Cluster:
    def __init__(self, runs: Runs, stack: Stack, output: Any) -> None:
        self.runs = runs
        self.stack = stack
        self.orchestrators: list[Popen[bytes]] = []
        self.workers: list[Popen[bytes]] = []
        self._output = output

    def add(self, role: str, number: int = 1) -> None:
        members = self.workers if role == "worker" else self.orchestrators
        members += [spawn(role, 0.1, self._output) for _ in range(number)]

    def end(self) -> None:
        for process in self.orchestrators + self.workers:
            process.kill()
            process.wait()

    async def now(self) -> Any:
        """The clock of PostgreSQL, as soon as it answers."""
        while True:
            try:
                ((now,),) = await self.runs.rows("SELECT clock_timestamp()")
            except Exception:
                await asyncio.sleep(0.01)
            else:
                return now

    async def until_some(self, query: str, number: int = 1) -> None:
        async with asyncio.timeout(120):
            while (await self.runs.rows(query))[0][0] < number:  # noqa: ASYNC110
                await asyncio.sleep(0.02)


async def kill_worker(cluster: Cluster) -> None:
    cluster.workers[0].kill()


async def replace_workers(cluster: Cluster) -> None:
    for worker in cluster.workers:
        worker.kill()
    cluster.add("worker", 4)


async def kill_orchestrator(cluster: Cluster) -> None:
    cluster.orchestrators[0].kill()


async def replace_orchestrator(cluster: Cluster) -> None:
    cluster.orchestrators[0].kill()
    cluster.add("orchestrator")


async def freeze_orchestrator(cluster: Cluster) -> None:
    cluster.orchestrators[0].send_signal(signal.SIGSTOP)


async def restart_postgres(cluster: Cluster) -> None:
    await asyncio.to_thread(cluster.stack.compose, "restart", "postgres")


async def empty_redis(cluster: Cluster) -> None:
    port, password = int(os.environ["REDIS_PORT"]), os.environ["REDIS_PASSWORD"]
    async with Redis(port=port, password=password) as redis:
        await redis.flushall()


# What happens, whether a standby is there, and whether steps have to be repeated.
SCENARIOS: dict[str, tuple[str, Callable[[Cluster], Awaitable[None]], bool, bool]] = {
    "worker": ("One of four workers is killed", kill_worker, False, True),
    "workers": ("All workers are killed, and four others start", replace_workers, False, True),
    "standby": ("The orchestrator is killed, a standby waits", kill_orchestrator, True, False),
    "restart": ("The orchestrator is killed and starts again", replace_orchestrator, False, False),
    "frozen": ("The orchestrator is frozen, a standby waits", freeze_orchestrator, True, False),
    "postgres": ("PostgreSQL restarts", restart_postgres, False, False),
    "redis": ("Redis loses everything", empty_redis, False, False),
}


@asynccontextmanager
async def working(runs: Runs, stack: Stack, *, standby: bool) -> AsyncIterator[Cluster]:
    """A cluster in the middle of more work than it can finish."""
    await runs.rows("TRUNCATE runs, workers CASCADE")
    workflow_id = await published(runs.api, shape("linear", 300))
    for _ in range(60):
        await start(runs.api, workflow_id)
    with tempfile.TemporaryFile() as output:
        cluster = Cluster(runs, stack, output)
        try:
            cluster.add("orchestrator")
            await asyncio.sleep(2)  # So that the first one is active.
            cluster.add("orchestrator", int(standby))
            cluster.add("worker", 4)
            await cluster.until_some("SELECT count(finished_at) FROM step_attempts", 500)
            yield cluster
        finally:
            cluster.end()


def shown(values: list[float]) -> str:
    return f"{statistics.median(values):.1f}, {max(values):.1f}" if values else "-"


async def measure(runs: Runs, stack: Stack, name: str) -> None:
    title, fail, standby, repeats = SCENARIOS[name]
    waited: list[list[float]] = [[], [], []]
    lost = []
    speeds = []
    for _ in range(TIMES):
        async with working(runs, stack, standby=standby) as cluster:
            before = await cluster.now()
            await asyncio.sleep(5)
            await fail(cluster)
            since = await cluster.now()
            if repeats:
                await cluster.until_some("SELECT count(*) FROM step_attempts WHERE attempt = 2")
            # The leases of a worker end within ten seconds, and so does a lost leadership.
            await asyncio.sleep(16)
            ((*moments, number),) = await runs.rows(SINCE, since=since)
            for values, moment in zip(waited, moments, strict=True):
                if moment:
                    values.append((moment - since).total_seconds())
            lost.append(number)
            ((later,),) = await runs.rows("SELECT clock_timestamp() - interval '6 s'")
            speeds.append(
                [(await runs.rows(SPEED, since=start))[0][0] for start in (before, since, later)]
            )
    speed = ", ".join(f"{statistics.median(column):.0f}" for column in zip(*speeds, strict=True))
    waits = " | ".join(map(shown, waited))
    print(f"| {title} | {waits} | {' / '.join(map(str, lost))} | {speed} |", flush=True)


async def scenario(runs: Runs) -> None:
    print(
        f"Median and longest of {TIMES} times, in seconds\n\n"
        "| What happens | Next message | Next claim | Last lost step starts again | "
        "Lost attempts | Steps/s before, in the 5 s after it, at the end |\n|" + " --- |" * 6,
        flush=True,
    )
    for name in sys.argv[1:] or SCENARIOS:
        await measure(runs, stack, name)


if __name__ == "__main__":
    os.environ.update(ENVIRONMENT | {"LOG_LEVEL": "ERROR"})
    load.SCENARIOS["failures"] = scenario
    stack = Stack()
    stack.compose("down", "--volumes")
    try:
        stack.compose("up", "--build", "--wait", "api")
        stack.compose("stop", "api")
        asyncio.run(load.run(["failures"]))
    finally:
        stack.compose("down", "--volumes")
