"""Measures how soon a lost attempt is noticed while its run is busy.

    uv run python tests/benchmarks/recovery.py [NAME...] [WORKERS...] > results.jsonl
    uv run python tests/benchmarks/recovery.py --table results.jsonl...

NAME is a part of the name of the loads, see LOADS. While real workers execute the runs, attempts
are started whose worker doesn't exist, with the functions of the product. That is what a worker
leaves behind that dies after its claim. Their leases are short, and only what comes after the end
of a lease is counted. All times come from one clock: PostgreSQL saves when each transaction was
committed, and watched_orchestrator.py notes what the orchestrator did.

Like scaling.py, this measures any release from outside. Execute it in the folder of that release.
docs/benchmarks/f24-recovery.md has the results.
"""

import asyncio
import json
import os
import random
import statistics
import subprocess
import sys
import tempfile
import time
from collections import defaultdict
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

ROOT = Path.cwd()
sys.path[:0] = [str(ROOT / "tests" / "benchmarks"), str(ROOT / "tests" / "integration")]

import load  # noqa: E402
from conftest import ENVIRONMENT, Stack  # noqa: E402
from engine import shape  # noqa: E402
from engines import Runs  # noqa: E402
from helpers import published, start  # noqa: E402
from scaling import cpu_of, machine, started  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession  # noqa: E402

from flowforge_core.builtin import BUILTIN_TYPES  # noqa: E402
from flowforge_core.definition import WorkflowDefinition  # noqa: E402
from flowforge_core.json_values import parse_strictly  # noqa: E402
from flowforge_core.planning import ExecutionPlan, StepStarted, plan_execution  # noqa: E402
from flowforge_shared.runs import Lease, lock_run, save_event  # noqa: E402

HERE = Path(__file__).resolve().parent
RELEASE = os.environ.get("RELEASE", "this")
LEASE = 0.5


@dataclass(frozen=True)
class Load:
    busy: int  # The parallel steps of the first run.
    others: int = 0  # Runs with 60 parallel steps each, which lose attempts in turn with it.
    together: int = 1  # Attempts of one run that are lost at the same moment.
    pause: float = 0.4  # Between two losses, on average.
    places: int = 4
    # Somebody holds the lock on another run, for 8 of 10 seconds. It has a lost attempt too.
    # Meanwhile, small runs arrive.
    frozen: bool = False


LOADS = {
    "one busy run": Load(4000),
    "a busy run and 12 others": Load(3000, others=12),
    "32 losses at once": Load(3000, together=32, pause=8),
    "8 times as many places": Load(3000, places=32),
    "beside a run that stays locked": Load(3000, frozen=True),
}

# Never sent, so that no worker is about to claim it. The first ones come next anyway.
NEXT = """
    SELECT node_id, attempt FROM steps
    WHERE run_id = :id AND state = 'ready' AND dispatched_at IS NULL AND attempt = 0
    ORDER BY node_id LIMIT 1
"""
LOST = """
    SELECT a.run_id::text, a.node_id, a.attempt, a.outcome,
        extract(epoch FROM a.lease_expires_at)::float,
        extract(epoch FROM a.finished_at)::float,
        extract(epoch FROM pg_xact_commit_timestamp(a.xmin))::float,
        extract(epoch FROM next.started_at)::float,
        extract(epoch FROM next.finished_at)::float
    FROM step_attempts a LEFT JOIN step_attempts next
        ON (next.run_id, next.node_id, next.attempt) = (a.run_id, a.node_id, a.attempt + 1)
    WHERE a.lease_owner = :owner
"""
LOCK = text("SELECT 1 FROM runs WHERE id = :id FOR UPDATE")
WRONG = """
    SELECT run_id, node_id FROM steps LEFT JOIN step_attempts a USING (run_id, node_id)
    WHERE run_id = ANY(:ids) GROUP BY run_id, node_id, steps.state
    HAVING steps.state <> 'succeeded' OR count(*) FILTER (WHERE outcome = 'succeeded') <> 1
        OR count(*) FILTER (WHERE outcome NOT IN ('succeeded', 'lost') OR outcome IS NULL) > 0
"""
WATCHED = """
    SELECT /* benchmark */ count(*),
        count(*) FILTER (WHERE wait_event_type = 'Lock'),
        count(*) FILTER (WHERE application_name = 'flowforge-orchestrator')
    FROM pg_stat_activity
    WHERE datname = current_database() AND application_name <> 'benchmark'
"""


class Losses:
    """Starts attempts whose worker doesn't exist."""

    def __init__(self, runs: Runs) -> None:
        self._runs = runs
        self._plans: dict[UUID, ExecutionPlan] = {}
        self.owner = uuid4()
        self.number = 0

    async def plan(self, run_id: UUID) -> ExecutionPlan:
        if run_id not in self._plans:
            ((document,),) = await self._runs.rows(
                "SELECT definition FROM workflow_versions JOIN runs USING (workflow_id) "
                "WHERE runs.id = :id",
                id=run_id,
            )
            definition = parse_strictly(WorkflowDefinition, document)
            self._plans[run_id] = plan_execution(definition, BUILTIN_TYPES)
        return self._plans[run_id]

    async def lose(self, run_id: UUID, number: int = 1, lease: float = LEASE) -> int:
        """Claim the next steps of a run like a worker that dies at once."""
        plan = await self.plan(run_id)
        async with AsyncSession(self._runs.database) as session, session.begin():
            saved = await lock_run(session, run_id)
            for done in range(number):
                found = (await session.execute(text(NEXT), {"id": run_id})).one_or_none()
                if found is None:
                    return done
                event = StepStarted(found.node_id, found.attempt + 1)
                kept = Lease(self.owner, lease)
                _, saved = await save_event(session, plan, saved, event, lease=kept)
        self.number += number
        return number


def spawn(role: str, load_: Load, watched: Path) -> load.Engine:
    script = str(HERE / "watched_orchestrator.py")
    command = [script] if role == "orchestrator" else ["-m", "flowforge_engine"]
    environment = {
        **os.environ,
        "LOG_LEVEL": "ERROR",
        "ENGINE_ROLE": role,
        "ENGINE_CONCURRENCY": str(load_.places),
        "DATABASE_POOL_SIZE": str(load_.places + 3),
        "ENGINE_DISPATCH_BACKLOG": str(max(20, load_.places * 4)),
        "WATCH_FILE": str(watched),
    }
    process = subprocess.Popen([sys.executable, *command], env=environment, stdout=sys.stderr)
    return load.Engine(process)  # type: ignore[arg-type]


async def sample(runs: Runs, into: list[tuple[int, int, int]]) -> None:
    while True:
        into += await runs.rows(WATCHED)  # type: ignore[arg-type]
        await asyncio.sleep(0.02)


async def submit(runs: Runs, steps: int, number: int = 1) -> list[UUID]:
    """Runs that no engine looks at yet, because they are cancelled."""
    workflow_id = await published(runs.api, shape("fan-out", steps + 1))
    ids = [UUID((await start(runs.api, workflow_id))["id"]) for _ in range(number)]
    await runs.rows(
        "UPDATE runs SET state = 'cancelled', finished_at = now() WHERE id = ANY(:ids)", ids=ids
    )
    return ids


async def let_go(runs: Runs, ids: list[UUID]) -> None:
    await runs.rows(
        "UPDATE runs SET state = 'pending', finished_at = NULL, created_at = clock_timestamp() "
        "WHERE id = ANY(:ids)",
        ids=ids,
    )


@asynccontextmanager
async def freezing(runs: Runs, losses: "Losses", small: list[UUID]) -> AsyncIterator[list[UUID]]:
    """One run stays locked, and small ones arrive. Yields those that have arrived so far."""
    (frozen,) = await submit(runs, 200)
    arrived: list[UUID] = []

    async def freeze() -> None:
        await let_go(runs, [frozen])
        await runs.wait(lambda: load.started(runs, str(frozen)))
        while True:
            async with runs.database.begin() as connection:
                await losses.lose(frozen)
                await connection.execute(LOCK, {"id": frozen})
                await asyncio.sleep(8)
            await asyncio.sleep(2)

    async def arrive() -> None:
        for run_id in small:
            await let_go(runs, [run_id])
            arrived.append(run_id)
            await asyncio.sleep(0.25)

    tasks = [asyncio.create_task(freeze()), asyncio.create_task(arrive())]
    try:
        yield arrived
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await runs.api.post(f"/runs/{frozen}/cancel")


async def measure(runs: Runs, name: str, workers: int) -> dict[str, Any]:
    chosen = LOADS[name]
    ids = await submit(runs, chosen.busy)
    if chosen.others:
        ids += await submit(runs, 60, chosen.others)
    small = await submit(runs, 1, 200) if chosen.frozen else []
    losses = Losses(runs)
    for run_id in ids:
        await losses.plan(run_id)
    samples: list[tuple[int, int, int]] = []
    with tempfile.TemporaryDirectory() as folder:
        watched = Path(folder) / "orchestrator.jsonl"
        processes = [spawn(role, chosen, watched) for role in ["worker"] * workers]
        processes.append(spawn("orchestrator", chosen, watched))
        await started(processes)
        cpu = [process.cpu() for process in processes]
        postgres = cpu_of("postgres")
        busy, everything = machine()
        await let_go(runs, ids)
        watching = asyncio.create_task(sample(runs, samples))
        ending = asyncio.create_task(load.ended(runs, [str(run_id) for run_id in ids]))
        await runs.wait(lambda: load.started(runs, str(ids[0])))
        elsewhere = Losses(runs)  # Those of the frozen run don't count.
        async with AsyncExitStack() as stack:
            if chosen.frozen:
                small = await stack.enter_async_context(freezing(runs, elsewhere, small))
            turn = 0
            chance = random.Random(1)  # noqa: S311 - the same moments for every release
            while await runs.rows(NEXT, id=ids[0]):
                await losses.lose(ids[turn % len(ids)], chosen.together)
                turn += 1
                await asyncio.sleep(chance.uniform(0.5, 1.5) * chosen.pause)
            await asyncio.wait_for(ending, 180)
        await asyncio.wait_for(load.ended(runs, [str(run_id) for run_id in small]), 30)
        watching.cancel()
        used = [p.cpu() - before for p, before in zip(processes, cpu, strict=True)]
        postgres = cpu_of("postgres") - postgres
        busy, everything = (a - b for a, b in zip(machine(), (busy, everything), strict=True))
        memory = [process.memory() for process in processes]
        for process in processes:
            process.process.terminate()
        for process in processes:
            await asyncio.to_thread(process.process.wait)
        transactions = [json.loads(line) for line in watched.read_text().splitlines()]
    # Each step has one accepted result, whatever was lost.
    assert await runs.rows(WRONG, ids=ids + small) == []
    found = await runs.rows(LOST, owner=losses.owner)
    assert {row[3] for row in found} == {"lost"}, found
    assert len(found) == losses.number
    ((took, steps, processing),) = await runs.rows(
        "SELECT extract(epoch FROM max(finished_at) - min(started_at))::float, count(*), "
        "sum(extract(epoch FROM finished_at - started_at)) FILTER (WHERE outcome = 'succeeded')"
        "::float FROM step_attempts WHERE run_id = ANY(:ids)",
        ids=ids,
    )
    return {
        "release": RELEASE,
        "load": name,
        "workers": workers,
        "steps_per_second": steps / took,
        "seconds": took,
        "losses": [explain(row, transactions, str(ids[0])) for row in found],
        "starts_ms": [
            value * 1000
            for value in await load.seconds(
                runs,
                "SELECT extract(epoch FROM started_at - created_at) FROM runs WHERE id = ANY(:ids)",
                [str(run_id) for run_id in small],
            )
        ],
        "searches_ms": [
            (s[2] - s[1]) * 1000
            for t in transactions
            if not t["lost"]
            for s in t["statements"]
            if s[3] == 0
        ],
        "given_up": sum("rollback" in t for t in transactions),
        "waiting_for_locks": statistics.mean(sample[1] for sample in samples),
        "connections": max(sample[0] for sample in samples),
        "orchestrator_connections": max(sample[2] for sample in samples),
        "utilization": processing / (took * workers * chosen.places),
        "worker_cores": sum(used[:-1]) / took,
        "orchestrator_cores": used[-1] / took,
        "postgres_cores": postgres / took,
        "machine_busy": busy / everything,
        "worker_mib": max(memory[:-1]),
        "orchestrator_mib": memory[-1],
    }


def explain(row: Any, transactions: list[dict[str, Any]], first: str) -> dict[str, Any]:
    """What happened when, in seconds after the end of the lease."""
    run_id, node, attempt, _, end, written, saved, again, done = row
    (own,) = (t for t in transactions if [run_id, node, attempt] in t["lost"])
    looks = [t["begin"] for t in transactions if t["begin"] >= end]
    locked = next(s for s in own["statements"] if s[0] in ("skip run", "lock run") and s[3])
    return {
        "busiest": run_id == first,
        "looked": min(looks, default=own["begin"]) - end,
        "locked": locked[2] - end,
        "written": written - end,
        "saved": saved - end,
        "again": again - end,
        "done": done - end,
        "waited_ms": (locked[2] - locked[1]) * 1000 if locked[0] == "lock run" else 0,
        "holding_ms": (own["commit"] - locked[2]) * 1000,
        "transaction_ms": (own["commit"] - own["begin"]) * 1000,
    }


async def scenario(runs: Runs) -> None:
    chosen = [a for a in sys.argv[1:] if not a.isdigit()]
    numbers = [int(a) for a in sys.argv[1:] if a.isdigit()] or [1, 2, 4, 8]
    for name in [name for name in LOADS if not chosen or any(part in name for part in chosen)]:
        for workers in numbers:
            began = time.time()
            print(json.dumps(await measure(runs, name, workers)), flush=True)
            print(f"{RELEASE}, {name}, {workers}: {time.time() - began:.0f} s", file=sys.stderr)


def shown(values: list[float], digits: int = 2) -> str:
    """Median, 95th and 99th percentile, and the longest."""
    if len(values) < 2:
        return " / ".join(f"{value:.{digits}f}" for value in values) or "-"
    parts = statistics.quantiles(values, n=100, method="inclusive")
    return " / ".join(f"{v:.{digits}f}" for v in (*(parts[i] for i in (49, 94, 98)), max(values)))


COLUMNS = {
    "Saved, s": ("saved", 2),
    "First look, s": ("looked", 2),
    "Started again, s": ("again", 2),
    "Ended, s": ("done", 2),
    "Wait for the lock, ms": ("waited_ms", 0),
    "Lock held, ms": ("holding_ms", 0),
    "Transaction, ms": ("transaction_ms", 0),
}
USE = {
    "Steps/s": ("steps_per_second", ".0f"),
    "Waiting for a lock": ("waiting_for_locks", ".1f"),
    "Given up": ("given_up", ".0f"),
    "Connections": ("connections", ".0f"),
    "of the orchestrator": ("orchestrator_connections", ".0f"),
    "Utilization": ("utilization", ".0%"),
    "Cores: workers": ("worker_cores", ".2f"),
    "orchestrator": ("orchestrator_cores", ".2f"),
    "PostgreSQL": ("postgres_cores", ".2f"),
    "Machine busy": ("machine_busy", ".0%"),
    "MiB: worker": ("worker_mib", ".0f"),
    "MiB: orchestrator": ("orchestrator_mib", ".0f"),
}


def table(files: list[str]) -> None:
    """Every loss of all measurements of the same thing together, and medians of the rest."""
    found: dict[tuple[int, int, str], list[dict[str, Any]]] = defaultdict(list)
    for file in files:
        for line in Path(file).read_text().splitlines():
            row = json.loads(line)
            found[list(LOADS).index(row["load"]), row["workers"], row["release"]].append(row)
    more = ["Those of other runs, s", "Empty search, ms", "Small runs start after, ms"]
    head = ["Load", "Workers", "Release", "Times", "Losses", *COLUMNS, *more, *USE]
    print("| " + " | ".join(head) + " |\n|" + " --- |" * len(head))
    for (load_, workers, release), rows in sorted(found.items()):
        losses = [loss for row in rows for loss in row["losses"]]
        others = [loss["saved"] for loss in losses if not loss["busiest"]]
        cells = [list(LOADS)[load_], str(workers), release, str(len(rows)), str(len(losses))]
        cells += [shown([loss[what] for loss in losses], n) for what, n in COLUMNS.values()]
        cells.append(shown(others))
        cells.append(shown([ms for row in rows for ms in row["searches_ms"]], 1))
        cells.append(shown([ms for row in rows for ms in row["starts_ms"]], 0))
        cells += [
            format(statistics.median(row[what] for row in rows), form)
            for what, form in USE.values()
        ]
        print("| " + " | ".join(cells) + " |")


if __name__ == "__main__":
    if sys.argv[1:2] == ["--table"]:
        table(sys.argv[2:])
        sys.exit()
    os.environ.update(ENVIRONMENT | {"LOG_LEVEL": "ERROR"})
    load.SCENARIOS["recovery"] = scenario
    with tempfile.TemporaryDirectory() as folder:
        extra = Path(folder) / "commits.yml"
        extra.write_text(
            "services: {postgres: {command: "
            '["postgres", "-c", "track_commit_timestamp=on", "-c", "max_connections=300"]}}\n'
        )
        files = os.environ.get("COMPOSE_FILE", "docker-compose.yml")
        os.environ["COMPOSE_FILE"] = f"{files}:{extra}"
        stack = Stack()
        stack.compose("down", "--volumes")
        try:
            stack.compose("up", "--build", "--wait", "api")
            stack.compose("stop", "api")
            asyncio.run(load.run(["recovery"]))
        finally:
            stack.compose("down", "--volumes")
