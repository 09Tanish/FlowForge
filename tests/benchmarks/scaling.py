"""Compares how fast 1, 2, 4 and 8 workers are, for several shapes of work and several releases.

    uv run python tests/benchmarks/scaling.py [NAME] [WORKERS...] > results.jsonl
    uv run python tests/benchmarks/scaling.py --table results.jsonl...

NAME is a part of the name of the loads, see LOADS. Everything is measured from outside: by
PostgreSQL, by Redis and by Linux. So the same file also measures an older release. Execute it with
the environment and in the folder of that release:

    cd OTHER_CHECKOUT && uv run python .../tests/benchmarks/scaling.py

Before Phase 2B, each "worker" is a complete engine. docs/benchmarks/phase-2b.md has the results.
"""

import asyncio
import json
import os
import statistics
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any
from uuid import UUID

ROOT = Path.cwd()
sys.path[:0] = [str(ROOT / "tests" / "benchmarks"), str(ROOT / "tests" / "integration")]

import load  # noqa: E402
from conftest import ENVIRONMENT, PROJECT, Stack  # noqa: E402
from engine import shape  # noqa: E402
from engines import Runs, node, workflow  # noqa: E402
from helpers import published, start  # noqa: E402
from redis.asyncio import Redis  # noqa: E402

from flowforge_engine.config import EngineSettings  # noqa: E402

HERE = Path(__file__).resolve().parent
HAS_ROLES = "engine_role" in EngineSettings.model_fields
RELEASE = os.environ.get("RELEASE", "this")
PLACES = 4


def mixed(steps: int) -> dict[str, Any]:
    """One of five steps passes something through, which takes time. All others are quick."""
    names = [f"s{i:05}" for i in range(steps - 1)]
    nodes = [node(n, "pass_through" if i % 5 == 0 else "constant") for i, n in enumerate(names)]
    for one in nodes:
        if one["type"] == "core.constant":
            one["settings"] = {"value": 1}
    return workflow(*nodes, edges=[f"start {name}" for name in names])


# The name, how many runs, their shape, the steps of each, and how long a node works.
LOADS: dict[str, tuple[int, str, int, float]] = {
    "one chain of 100": (1, "linear", 100, 0),
    "one chain of 400": (1, "linear", 400, 0),
    "one fan-out of 1000": (1, "fan-out", 1000, 0),
    "one wide join of 500": (1, "wide join", 500, 0),
    "one with 100 branches": (1, "branching", 501, 0),
    "40 fan-outs of 25": (40, "fan-out", 25, 0),
    "100 chains of 10": (100, "linear", 10, 0),
    "one fan-out of 400, 100 ms each": (1, "fan-out", 400, 0.1),
    "40 chains of 10, 100 ms each": (40, "linear", 10, 0.1),
    "20 mixed, 200 ms for one of five": (20, "mixed", 50, 0.2),
    "size 10, fan-out": (1, "fan-out", 10, 0),
    "size 100, fan-out": (1, "fan-out", 100, 0),
    "size 10000, fan-out": (1, "fan-out", 10_000, 0),
}


def cpu_of(service: str) -> float:
    """CPU seconds of a container, with version 2 or 1 of the control groups."""
    read = "cd /sys/fs/cgroup; cat cpu.stat 2>/dev/null || cat cpuacct/cpuacct.usage"
    query = ["docker", "exec", f"{PROJECT}-{service}-1", "sh", "-c", read]
    text = subprocess.run(query, capture_output=True, text=True, check=True).stdout
    if "usage_usec" in text:
        return int(text.split("usage_usec ")[1].split()[0]) / 1e6
    return int(text) / 1e9


def machine() -> tuple[int, int]:
    """The busy time and all time of the processors, whatever used them."""
    times = [int(value) for value in Path("/proc/stat").read_text().split("\n")[0].split()[1:9]]
    return sum(times) - times[3] - times[4], sum(times)


class Watch:
    """Samples what is only visible while it happens."""

    def __init__(self, runs: Runs, redis: Redis) -> None:
        self._runs = runs
        self._redis = redis
        self.waiting: list[int] = []  # Connections that wait for a lock of another one.
        self.open: list[int] = []
        self.backlog: list[int] = []

    async def __call__(self) -> None:
        while True:
            ((opened, waiting),) = await self._runs.rows("""
                SELECT /* benchmark */ count(*), count(*) FILTER (WHERE wait_event_type = 'Lock')
                FROM pg_stat_activity
                WHERE datname = current_database() AND application_name <> 'benchmark'
            """)
            self.open.append(opened)
            self.waiting.append(waiting)
            self.backlog.append(await self._redis.xlen("flowforge:steps"))
            await asyncio.sleep(0.02)


def spawn(role: str, seconds: float, output: Any) -> subprocess.Popen[bytes]:
    environment = {
        **os.environ,
        "LOG_LEVEL": "INFO",  # At the end, each process logs its numbers.
        "ENGINE_ROLE": role,
        "ENGINE_CONCURRENCY": str(PLACES),
        "HANDLER_SECONDS": str(seconds),
    }
    return subprocess.Popen(
        [sys.executable, str(HERE / "working_engine.py")], env=environment, stdout=output
    )


async def started(processes: list[load.Engine]) -> None:
    """Starting Python needs a second of a processor for each process. Then they only wait."""
    used, before = [process.cpu() for process in processes], [-1.0] * len(processes)
    while min(used) < 0.3 or any(a - b > 0.05 for a, b in zip(used, before, strict=True)):
        await asyncio.sleep(0.5)
        used, before = [process.cpu() for process in processes], used


async def measure(runs: Runs, redis: Redis, name: str, workers: int) -> dict[str, Any]:
    amount, kind, size, seconds = LOADS[name]
    body = mixed(size) if kind == "mixed" else shape(kind, size)
    workflow_id = await published(runs.api, body)
    ids = [(await start(runs.api, workflow_id))["id"] for _ in range(amount)]
    keys = {"ids": [UUID(run_id) for run_id in ids]}
    # No engine looks at a cancelled run. So all of them begin when every process waits for work.
    await runs.rows(
        "UPDATE runs SET state = 'cancelled', finished_at = now() WHERE id = ANY(:ids)", **keys
    )
    watch = Watch(runs, redis)
    with tempfile.TemporaryFile() as output:
        roles = ["worker"] * workers + (["orchestrator"] if HAS_ROLES else [])
        processes = [load.Engine(spawn(role, seconds, output)) for role in roles]  # type: ignore[arg-type]
        await started(processes)
        await runs.rows("SELECT /* benchmark */ pg_stat_statements_reset()")
        before = {service: cpu_of(service) for service in ("postgres", "redis")}
        cpu_before = [process.cpu() for process in processes]
        busy, everything = machine()
        await runs.rows(
            "UPDATE runs SET state = 'pending', finished_at = NULL WHERE id = ANY(:ids)", **keys
        )
        watching = asyncio.create_task(watch())
        ending = asyncio.create_task(load.ended(runs, ids))
        while not ending.done():
            assert all(process.process.poll() is None for process in processes)  # type: ignore[attr-defined]
            await asyncio.wait([ending], timeout=1)
        watching.cancel()
        used = {service: cpu_of(service) - cpu for service, cpu in before.items()}
        engine_cpu = [p.cpu() - cpu for p, cpu in zip(processes, cpu_before, strict=True)]
        busy, everything = (
            after - b for after, b in zip(machine(), (busy, everything), strict=True)
        )
        memory = [process.memory() for process in processes]
        for process in processes:
            process.process.terminate()
        for process in processes:
            await asyncio.to_thread(process.process.wait)
        output.seek(0)
        entries = [json.loads(line) for line in output.read().splitlines()]
    counts: Counter[str] = Counter()
    for entry in entries:
        counts.update(entry.get("counts", {}))
    # From the first claim to the last result.
    ((took, steps, repeated),) = await runs.rows(
        "SELECT extract(epoch FROM max(finished_at) - min(started_at))::float, count(*), "
        "count(*) FILTER (WHERE attempt > 1) FROM step_attempts WHERE run_id = ANY(:ids)",
        **keys,
    )
    ((calls, transactions),) = await runs.rows("""
        SELECT /* benchmark */ sum(calls)::int, sum(calls) FILTER (WHERE query = 'COMMIT')::int
        FROM pg_stat_statements JOIN pg_database d ON d.oid = dbid
        WHERE datname = current_database() AND query !~ 'benchmark'
    """)
    states = await runs.rows("SELECT DISTINCT state FROM runs WHERE id = ANY(:ids)", **keys)
    assert states == [("succeeded",)], states
    processing = await load.step_times(runs, ids)
    lasting = await load.seconds(
        runs,
        "SELECT extract(epoch FROM finished_at - started_at) FROM runs WHERE id = ANY(:ids)",
        ids,
    )
    delivery = await load.seconds(
        runs,
        "SELECT extract(epoch FROM started_at - dispatched_at) FROM steps "
        "JOIN step_attempts USING (run_id, node_id) WHERE run_id = ANY(:ids) "
        "AND dispatched_at IS NOT NULL",
        ids,
    )
    whole = max(took, 0.001)
    return {
        "release": RELEASE,
        "load": name,
        "workers": workers,
        "steps_per_second": steps / whole,
        "runs_per_second": amount / whole,
        "seconds": took,
        "step_ms": cuts(processing),
        "run_ms": cuts(lasting),
        "delivery_ms": cuts(delivery),
        "lock_wait_ms_per_step": statistics.mean(watch.waiting) * whole / steps * 1000,
        "statements_per_step": calls / steps,
        "transactions_per_step": transactions / steps,
        "backlog": max(watch.backlog),
        "connections": max(watch.open),
        "engine_cores": sum(engine_cpu) / whole,
        "orchestrator_cores": engine_cpu[-1] / whole if HAS_ROLES else None,
        "postgres_cores": used["postgres"] / whole,
        "redis_cores": used["redis"] / whole,
        "machine_busy": busy / everything,
        "memory_mib": max(memory),
        "utilization": sum(processing) / (whole * workers * PLACES),
        "sent_again": counts["message_sent.again"],
        "refused": sum(n for what, n in counts.items() if what.startswith("claim_refused")),
        "sent": counts["message_sent.first"] + counts["message_sent.again"],
        "steps": steps,
        "repeated": repeated,
    }


def cuts(values: list[float]) -> list[float]:
    """Median, 95th and 99th percentile in milliseconds."""
    if not values:
        return []
    if len(values) == 1:
        return [values[0] * 1000] * 3
    parts = statistics.quantiles(values, n=100, method="inclusive")
    return [parts[i] * 1000 for i in (49, 94, 98)]


async def scenario(runs: Runs) -> None:
    await runs.rows("CREATE EXTENSION IF NOT EXISTS pg_stat_statements")
    chosen = [a for a in sys.argv[1:] if not a.isdigit()]
    numbers = [int(a) for a in sys.argv[1:] if a.isdigit()] or [1, 2, 4, 8]
    names = [name for name in LOADS if not chosen or any(part in name for part in chosen)]
    port, password = int(os.environ["REDIS_PORT"]), os.environ["REDIS_PASSWORD"]
    async with Redis(port=port, password=password) as redis:
        for name in names:
            for workers in numbers:
                print(json.dumps(await measure(runs, redis, name, workers)), flush=True)


def table(files: list[str]) -> None:
    """Medians of all measurements of the same thing."""
    found: dict[tuple[str, int, str], list[dict[str, Any]]] = defaultdict(list)
    for file in files:
        for line in Path(file).read_text().splitlines():
            row = json.loads(line)
            found[row["load"], row["workers"], row["release"]].append(row)

    def middle(rows: list[dict[str, Any]], name: str) -> float:
        return statistics.median(row[name] for row in rows)

    def middles(rows: list[dict[str, Any]], name: str) -> str:
        columns = zip(*(row[name] for row in rows if row[name]), strict=True)
        return " / ".join(f"{statistics.median(column):.0f}" for column in columns) or "-"

    order = list(LOADS)
    print(
        "| Load | Workers | Release | Times | Steps/s | lowest to highest | Runs/s | Seconds | "
        "Step ms | Run ms | Delivery ms | Lock wait, ms per step | Statements per step | "
        "Most waiting | Connections | Cores: engine, PostgreSQL, Redis | MiB | Utilization | "
        "Sent again | Refused |"
    )
    print("|" + " --- |" * 20)
    for (name, workers, release), rows in sorted(
        found.items(), key=lambda item: (order.index(item[0][0]), item[0][1], item[0][2])
    ):
        speeds = [row["steps_per_second"] for row in rows]
        print(
            f"| {name} | {workers} | {release} | {len(rows)} | {statistics.median(speeds):.0f} | "
            f"{min(speeds):.0f} to {max(speeds):.0f} | {middle(rows, 'runs_per_second'):.2f} | "
            f"{middle(rows, 'seconds'):.1f} | {middles(rows, 'step_ms')} | "
            f"{middles(rows, 'run_ms')} | {middles(rows, 'delivery_ms')} | "
            f"{middle(rows, 'lock_wait_ms_per_step'):.1f} | "
            f"{middle(rows, 'statements_per_step'):.1f} | {middle(rows, 'backlog'):.0f} | "
            f"{middle(rows, 'connections'):.0f} | {middle(rows, 'engine_cores'):.2f}, "
            f"{middle(rows, 'postgres_cores'):.2f}, {middle(rows, 'redis_cores'):.2f} | "
            f"{middle(rows, 'memory_mib'):.0f} | {middle(rows, 'utilization'):.0%} | "
            f"{middle(rows, 'sent_again'):.0f} | {middle(rows, 'refused'):.0f} |"
        )


if __name__ == "__main__":
    if sys.argv[1:2] == ["--table"]:
        table(sys.argv[2:])
        sys.exit()
    os.environ.update(ENVIRONMENT | {"LOG_LEVEL": "ERROR"})
    load.SCENARIOS["scaling"] = scenario
    with tempfile.TemporaryDirectory() as folder:
        extra = Path(folder) / "statistics.yml"
        command = '["postgres", "-c", "shared_preload_libraries=pg_stat_statements"]'
        extra.write_text(f"services: {{postgres: {{command: {command}}}}}\n")
        files = os.environ.get("COMPOSE_FILE", "docker-compose.yml")
        os.environ["COMPOSE_FILE"] = f"{files}:{extra}"
        stack = Stack()
        stack.compose("down", "--volumes")
        try:
            stack.compose("up", "--build", "--wait", "api")
            stack.compose("stop", "api")
            asyncio.run(load.run(["scaling"]))
        finally:
            stack.compose("down", "--volumes")
