"""Works for a long time with breakdowns, and checks every 15 seconds whether something grows.

    uv run python tests/reliability/endurance.py --minutes 30 --workers 2 --share 0.5 \\
        --every 300 --faults worker,redis --output endurance-30min.jsonl

docs/architecture/reliability-testing.md has the load, the limits and the reasons. Everything is a
Compose project of its own (TEST_SLOT), which is removed at the end. PostgreSQL and Redis may be
stopped and emptied. A test that is interrupted writes no verdict, and counts as NOT RUN.
"""

import argparse
import asyncio
import contextlib
import json
import os
import platform
import random
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "tests" / "integration")]

from conftest import ENVIRONMENT, PROJECT, Stack  # noqa: E402
from engines import Runs, chain, node, workflow  # noqa: E402
from helpers import key, published  # noqa: E402
from httpx import ASGITransport, AsyncClient, HTTPError  # noqa: E402
from nodes import TYPES, Outside, call  # noqa: E402
from processes import Cluster, Member  # noqa: E402
from redis.asyncio import Redis  # noqa: E402
from redis.exceptions import RedisError  # noqa: E402
from sqlalchemy.exc import SQLAlchemyError  # noqa: E402

import flowforge_api.runs as api_runs  # noqa: E402
import flowforge_api.workflows as api_workflows  # noqa: E402
from flowforge_api.config import ApiSettings  # noqa: E402
from flowforge_api.main import create_app  # noqa: E402
from flowforge_core.builtin import BUILTIN_TYPES  # noqa: E402
from flowforge_core.contracts import NodeRegistry  # noqa: E402

SAMPLE_SECONDS = 15.0
COMMIT = subprocess.run(
    ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True, cwd=ROOT
).stdout.strip()
STREAM = "reliability:steps"
# As in production, except that a breakdown is noticed soon enough for a test of 30 minutes.
ENGINE = {
    "ENGINE_POLL_SECONDS": "0.5",
    "ENGINE_LEASE_SECONDS": "30",
    "ENGINE_RECONCILE_SECONDS": "30",
    "ENGINE_REDELIVERY_SECONDS": "10",
    "ENGINE_HEARTBEAT_SECONDS": "5",
    "ENGINE_LEADER_SECONDS": "10",
    "ENGINE_STREAM": STREAM,
    "WITH_TEST_NODES": "yes",
    "LOG_LEVEL": "INFO",
    "POSTGRES_DB": "flowforge",
}


def small(steps: int) -> dict[str, Any]:
    """Half in a row, half side by side."""
    names = [f"s{number:05}" for number in range(steps)]
    half = steps // 2
    edges = [f"{a} {b}" for a, b in zip(["start", *names[: half - 1]], names[:half], strict=True)]
    return workflow(*map(node, names), edges=edges + [f"start {name}" for name in names[half:]])


def slow_chain() -> dict[str, Any]:
    names = [f"w{number}" for number in range(8)]
    waits = [
        {"id": n, "type": "test.wait", "type_version": 1, "name": n, "settings": {"seconds": 0.1}}
        for n in names
    ]
    pairs = zip(["start", *names], names, strict=False)
    return workflow(*waits, edges=[f"{a} {b}" for a, b in pairs])


def wide(steps: int) -> dict[str, Any]:
    names = [f"s{number:05}" for number in range(steps)]
    return workflow(*map(node, names), edges=[f"start {name}" for name in names])


BUSY, BAD = "service_failed", "authentication_failed"
# The share of all runs, their workflow, how many steps each has, and how it must end.
MIX: dict[str, tuple[float, Any, int, str]] = {
    "small-5": (0.20, lambda: small(5), 6, "succeeded"),
    "small-12": (0.20, lambda: small(12), 13, "succeeded"),
    "small-25": (0.20, lambda: small(25), 26, "succeeded"),
    "slow": (0.20, slow_chain, 9, "succeeded"),
    "large": (0.10, lambda: wide(400), 401, "succeeded"),
    "retried": (
        0.05,
        lambda: workflow(
            call("call", BUSY, max_retries=2, jitter="none"),
            node("after"),
            edges=["start call", "call after"],
        ),
        3,
        "succeeded",
    ),
    "failed": (
        0.04,
        lambda: workflow(
            node("before"),
            call("call", BAD),
            call("charge", kind="charge"),
            edges=["start before", "before call", "call charge"],
        ),
        4,
        "failed",
    ),
    "cancelled": (0.01, lambda: chain(200), 201, "cancelled"),
}
STEPS_PER_RUN = sum(share * steps for share, _, steps, _ in MIX.values())


def more_open(before: dict[str, dict[str, int]], after: dict[str, dict[str, int]]) -> list[str]:
    """Threads and files that weren't open before the test.

    The active orchestrator has more of them than the other one, and breakdowns change who is
    active. So the one with more is compared with the one that had more, whatever their names are.
    """
    found = []
    for what in ("threads", "files"):
        for role in ("orchestrator", "worker"):
            old, new = (
                {place: p[what] for place, p in all_.items() if place.startswith(role)}
                for all_ in (before, after)
            )
            if role == "orchestrator":
                old, new = (
                    dict(
                        zip(
                            ("standby orchestrator", "active orchestrator"),
                            sorted(v.values()),
                            strict=False,
                        )
                    )
                    for v in (old, new)
                )
            found += [
                f"{place} has more {what}: {old[place]}, then {count}"
                for place, count in new.items()
                if place in old and count > old[place]
            ]
    return found


class Test:
    def __init__(self, options: argparse.Namespace, runs: Runs, stack: Stack, log: Path) -> None:
        self.options, self.runs, self.stack = options, runs, stack
        self.cluster = Cluster(stack, log)
        self.outside = Outside(log.with_name("outside"))
        self.random = random.Random(options.seed)  # noqa: S311 - not a secret
        self.members: dict[str, Member] = {}
        self.engine = dict(ENGINE)
        if options.cached_steps:
            self.engine["CACHED_STEPS"] = str(options.cached_steps)
        self.workflows: dict[str, str] = {}
        self.submitted: list[tuple[str, str]] = []  # Only of runs whose answer arrived.
        self.unclear = 0  # Requests without an answer, during an outage.
        self.faults: list[dict[str, Any]] = []
        self.samples: list[dict[str, Any]] = []
        self.began = time.monotonic()
        self.generation = 0
        self.follow: set[asyncio.Task[None]] = set()
        self.redis = Redis(
            port=int(ENVIRONMENT["REDIS_PORT"]), password=ENVIRONMENT["REDIS_PASSWORD"]
        )
        self.output = Path(options.output).open("w")  # noqa: SIM115 - open until the end

    def write(self, kind: str, **row: Any) -> None:
        row = {"kind": kind, "second": round(time.monotonic() - self.began, 1), **row}
        self.output.write(json.dumps(row) + "\n")
        self.output.flush()
        if kind != "sample":
            print(json.dumps(row), flush=True)

    # The processes

    async def start_worker(self, place: str) -> None:
        self.generation += 1
        name = f"{place}-{self.generation}"
        self.members[place] = await self.cluster.worker(name, **self.engine)

    async def start_all(self) -> None:
        for place in ("orchestrator-a", "orchestrator-b"):
            self.members[place] = await self.cluster.orchestrator(place, **self.engine)
        for number in range(self.options.workers):
            await self.start_worker(f"worker-{number}")

    # The load

    async def submit(self, kind: str) -> None:
        try:
            response = await self.runs.api.post(
                f"/workflows/{self.workflows[kind]}/runs", json={}, headers=key()
            )
        except (HTTPError, OSError, SQLAlchemyError):
            self.unclear += 1
            return
        if response.status_code != 201:
            self.unclear += 1
            return
        run_id = response.json()["id"]
        self.submitted.append((run_id, kind))
        if kind in ("failed", "cancelled"):
            task = asyncio.create_task(self._go_on(run_id, kind))
            self.follow.add(task)
            task.add_done_callback(self.follow.discard)

    async def _go_on(self, run_id: str, kind: str) -> None:
        """Cancel a run after a moment, or continue one that has failed, as a person would."""
        while True:
            await asyncio.sleep(1 if kind == "cancelled" else 5)
            with contextlib.suppress(HTTPError, OSError, SQLAlchemyError):
                if kind == "cancelled":
                    answer = await self.runs.api.post(f"/runs/{run_id}/cancel")
                    if answer.status_code in (200, 409):
                        return
                    continue
                state = (await self.runs.api.get(f"/runs/{run_id}")).json().get("state")
                if state == "failed":
                    answer = await self.runs.api.post(f"/runs/{run_id}/recovery", json={})
                    if answer.status_code in (200, 201):
                        self.submitted.append((answer.json()["id"], "continued"))
                        return

    async def arrivals(self, rate: float, until: float) -> None:
        """Runs at random times, as many as give `rate` steps each second on average."""
        kinds = list(MIX)
        shares = [MIX[kind][0] for kind in kinds]
        pending: set[asyncio.Task[None]] = set()
        next_at = time.monotonic()
        while next_at < until:
            next_at += self.random.expovariate(rate / STEPS_PER_RUN)
            await asyncio.sleep(max(0, next_at - time.monotonic()))
            task = asyncio.create_task(self.submit(self.random.choices(kinds, shares)[0]))
            pending.add(task)
            task.add_done_callback(pending.discard)
        await asyncio.gather(*pending)

    async def capacity(self) -> float:
        """Steps for each second with more work than can be done, for one minute."""
        for _ in range(3):
            for kind, (share, *_) in MIX.items():
                for _ in range(round(share * 100)):
                    await self.submit(kind)
        begun = time.monotonic()
        before = await self.finished()
        while await self.open_runs() and time.monotonic() < begun + 60:  # noqa: ASYNC110 - it is in the database
            await asyncio.sleep(0.5)
        reached = (await self.finished() - before) / (time.monotonic() - begun)
        await self.drain(300)
        return reached

    # What can be seen

    async def one(self, query: str, **values: Any) -> Any:
        return (await self.runs.rows(query, **values))[0][0]

    async def finished(self) -> int:
        return int(await self.one("SELECT count(*) FROM step_attempts WHERE outcome = 'succeeded'"))

    async def open_runs(self) -> int:
        query = "SELECT count(*) FROM runs WHERE state IN ('pending', 'running')"
        return int(await self.one(query))

    async def drain(self, seconds: float) -> bool:
        latest = time.monotonic() + seconds
        while time.monotonic() < latest:
            with contextlib.suppress(OSError, SQLAlchemyError):
                if not await self.open_runs():
                    return True
            await asyncio.sleep(1)
        return False

    def of_processes(self) -> dict[str, dict[str, int]]:
        found = {}
        for place, member in self.members.items():
            with contextlib.suppress(OSError, KeyError):  # It may just have been killed.
                folder = Path(f"/proc/{member.process.pid}")
                status = dict(
                    line.split(":", 1) for line in (folder / "status").read_text().splitlines()
                )
                found[place] = {
                    "pid": member.process.pid,
                    "memory_kib": int(status["VmRSS"].split()[0]),
                    "threads": int(status["Threads"]),
                    "files": len(list((folder / "fd").iterdir())),
                }
        return found

    async def sample(self) -> dict[str, Any]:
        row: dict[str, Any] = {"processes": self.of_processes()}
        try:
            ((row["steps"], row["lost"], row["late_leases"]),) = await self.runs.rows(
                "SELECT count(*) FILTER (WHERE outcome = 'succeeded'), "
                "count(*) FILTER (WHERE outcome = 'lost'), count(*) FILTER (WHERE outcome IS NULL "
                "AND lease_expires_at < now() - interval '5 s') FROM step_attempts"
            )
            ((row["pending"], row["running"]),) = await self.runs.rows(
                "SELECT count(*) FILTER (WHERE state = 'pending'), "
                "count(*) FILTER (WHERE state = 'running') FROM runs"
            )
            row["still"] = await self.one(
                "SELECT count(*) FROM runs WHERE state = 'running' AND NOT parked AND "
                "(SELECT max(occurred_at) FROM run_events WHERE run_id = runs.id) "
                "< now() - interval '5 min'"
            )
            row["workers"] = await self.one(
                "SELECT count(*) FROM workers WHERE state = 'healthy' AND expires_at > now()"
            )
            row["database_bytes"] = await self.one("SELECT pg_database_size(current_database())")
            row["connections"] = await self.one(
                "SELECT count(*) FROM pg_stat_activity WHERE application_name LIKE 'flowforge-%'"
            )
        except (OSError, SQLAlchemyError) as error:
            row["postgres"] = type(error).__name__
        try:
            row["messages"] = await self.redis.xlen(STREAM)
        except (OSError, RedisError) as error:
            row["redis"] = type(error).__name__
        self.write("sample", **row)
        row["second"] = time.monotonic() - self.began
        self.samples.append(row)
        return row

    async def watch(self, until: float) -> None:
        while time.monotonic() < until:
            began = time.monotonic()
            await self.sample()
            await asyncio.sleep(max(0, SAMPLE_SECONDS - (time.monotonic() - began)))

    # The breakdowns

    async def break_something(self, until: float) -> None:
        kinds = self.options.faults.split(",") if self.options.faults else []
        number = 0
        next_at = time.monotonic() + self.options.every
        while kinds and next_at < until - 120:
            await asyncio.sleep(max(0, next_at - time.monotonic()))
            kind = kinds[number % len(kinds)]
            number += 1
            began = time.monotonic()
            about = await getattr(self, f"fault_{kind}")()
            ended = time.monotonic()
            row = {"fault": kind, "began": began - self.began, "ended": ended - self.began, **about}
            self.faults.append(row)
            self.write("fault", **row)
            next_at += self.options.every

    async def fault_worker(self) -> dict[str, Any]:
        place = f"worker-{self.random.randrange(self.options.workers)}"
        await self.members[place].kill()
        await asyncio.sleep(1)
        await self.start_worker(place)
        return {"place": place}

    async def fault_orchestrator(self) -> dict[str, Any]:
        """The active one, if it is known. The other one takes over."""
        taken, given = "Became the active orchestrator", "No longer the active orchestrator"
        places = [p for p in self.members if p.startswith("orchestrator")]
        active = [
            p for p in places if self.members[p].said(taken) > self.members[p].said(given)
        ] or places
        await self.members[active[0]].kill()
        await asyncio.sleep(2)
        self.generation += 1
        name = f"{active[0]}-{self.generation}"
        self.members[active[0]] = await self.cluster.orchestrator(name, **self.engine)
        return {"place": active[0]}

    async def fault_freeze(self) -> dict[str, Any]:
        """A worker stands still for longer than its leases last."""
        place = f"worker-{self.random.randrange(self.options.workers)}"
        self.members[place].freeze()
        await asyncio.sleep(40)
        self.members[place].thaw()
        return {"place": place, "seconds": 40}

    async def fault_redis(self) -> dict[str, Any]:
        await self.redis.flushall()
        return {}

    async def _stopped(self, service: str, seconds: float) -> dict[str, Any]:
        await asyncio.to_thread(self.stack.compose, "stop", "--timeout", "10", service)
        await asyncio.sleep(seconds)
        await asyncio.to_thread(self.stack.compose, "start", "--wait", service)
        return {"seconds": seconds}

    async def fault_redis_away(self) -> dict[str, Any]:
        return await self._stopped("redis", self.options.outage)

    async def fault_postgres_away(self) -> dict[str, Any]:
        return await self._stopped("postgres", self.options.outage)

    # The whole test

    async def __call__(self) -> bool:
        for kind, (_, body, *_) in MIX.items():
            self.workflows[kind] = await published(self.runs.api, body())
        await self.start_all()
        reached = self.options.capacity or await self.capacity()
        rate = reached * self.options.share
        # A process opens its threads and connections when it first needs them, some only after
        # minutes with this load.
        await self.arrivals(rate, time.monotonic() + self.options.warm_up * 60)
        await self.drain(60)
        await asyncio.gather(*self.follow)
        await self.drain(60)
        idle = await self.settled()
        self.write(
            "begin",
            options=vars(self.options),
            commit=COMMIT,
            machine={"cores": os.cpu_count(), "system": platform.platform()},
            started_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            steps_per_second_at_most=round(reached, 1),
            steps_per_second_wanted=round(rate, 1),
            idle=idle,
        )
        begun = time.monotonic()
        steps_before = await self.finished()
        until = begun + self.options.minutes * 60
        await asyncio.gather(
            self.arrivals(rate, until), self.watch(until), self.break_something(until)
        )
        lasted = time.monotonic() - begun
        steps = await self.finished() - steps_before
        is_empty = await self.drain(max(300, 2 * self.options.outage))
        await asyncio.gather(*self.follow)
        is_empty = is_empty and await self.drain(120)
        at_the_end = await self.settled()
        problems = await self.problems(idle, at_the_end, begun - self.began, is_empty=is_empty)
        self.write(
            "verdict",
            result="FAIL" if problems else "PASS",
            problems=problems,
            minutes=round(lasted / 60, 2),
            finished_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            runs=len(self.submitted),
            requests_without_answer=self.unclear,
            steps=steps,
            steps_per_second=round(steps / lasted, 1),
            faults=len(self.faults),
            at_the_end=at_the_end,
        )
        return not problems

    async def settled(self) -> dict[str, Any]:
        """What remains without work, after everything that ends by itself."""
        await asyncio.sleep(35)
        return await self.sample()

    async def problems(
        self, idle: dict[str, Any], end: dict[str, Any], since: float, *, is_empty: bool
    ) -> list[str]:
        found = [] if is_empty else ["runs that never ended"]
        found += self._growth(since) + self._limits(idle, end, since)
        found += await self._correctness()
        return found

    def _growth(self, since: float) -> list[str]:
        """The memory of each process that lived long enough, without its first tenth."""
        lives: dict[tuple[str, int], list[tuple[float, int]]] = {}
        for sample in self.samples:
            if sample["second"] >= since:
                for place, process in sample["processes"].items():
                    lives.setdefault((place, process["pid"]), []).append(
                        (sample["second"] / 3600, process["memory_kib"])
                    )
        found = []
        for (place, _), values in lives.items():
            later = values[len(values) // 10 :]
            if len(later) < 40:  # Ten minutes. A line through less says nothing.
                continue
            hours, memory = zip(*later, strict=True)
            slope, begin = statistics.linear_regression(hours, memory)
            grown = slope * (hours[-1] - hours[0])
            level = begin + slope * hours[0]
            self.write(
                "memory",
                place=place,
                minutes=round((hours[-1] - hours[0]) * 60, 1),
                mib=round(level / 1024, 1),
                grown_mib=round(grown / 1024, 1),
                percent_per_hour=round(100 * slope / level, 1),
            )
            if slope / level > 0.05 and grown > 20 * 1024:
                found.append(f"the memory of {place} grows")
        return found

    def _limits(self, idle: dict[str, Any], end: dict[str, Any], since: float) -> list[str]:
        found = more_open(idle["processes"], end["processes"])
        if end.get("connections", 0) > idle["connections"]:
            found.append(f"more connections: {idle['connections']}, then {end['connections']}")
        if end.get("messages"):
            found.append(f"{end['messages']} messages remain")
        if end.get("workers") != self.options.workers:
            found.append(f"{end.get('workers')} healthy workers at the end")
        # Around a breakdown, for as long as it may take to be repaired. Leases last 30 seconds.
        quiet = [
            sample
            for sample in self.samples
            if sample["second"] >= since
            and not any(
                f["began"] - 1 <= sample["second"] <= f["ended"] + 2 * f.get("seconds", 0) + 60
                for f in self.faults
            )
        ]
        for what, limit in (("messages", 40), ("late_leases", 0), ("still", 0)):
            worst = max((s.get(what, 0) for s in quiet), default=0)
            if worst > limit:
                found.append(f"{what}: {worst}, more than {limit}, without a breakdown")
        fewest = min((s.get("workers", self.options.workers) for s in quiet), default=0)
        if fewest < self.options.workers:
            found.append(f"only {fewest} healthy workers without a breakdown")
        if not self.faults and end.get("lost"):
            found.append("lost attempts without a breakdown")
        found += self._slower(since)
        return found

    def _slower(self, since: float) -> list[str]:
        """Compare how much work was open, because the load is the same all the time."""
        during = [s for s in self.samples if s["second"] >= since and "steps" in s][:-1]
        tenth = max(2, len(during) // 10)
        speeds = [
            (part[-1]["steps"] - part[0]["steps"]) / (part[-1]["second"] - part[0]["second"])
            for part in (during[:tenth], during[-tenth:])
        ]
        waiting = [
            statistics.median(s["pending"] + s["running"] for s in part)
            for part in (during[:tenth], during[-tenth:])
        ]
        self.write(
            "speed",
            first_tenth=round(speeds[0], 1),
            last_tenth=round(speeds[1], 1),
            open_runs_first=waiting[0],
            open_runs_last=waiting[1],
        )
        if speeds[1] < 0.9 * speeds[0]:
            return [f"slower: {speeds[0]:.1f} steps per second, then {speeds[1]:.1f}"]
        return []

    async def _correctness(self) -> list[str]:
        found = []
        states = dict(await self.runs.rows("SELECT CAST(id AS text), state FROM runs"))
        wrong: dict[str, int] = {}
        for run_id, kind in self.submitted:
            expected = "succeeded" if kind == "continued" else MIX[kind][3]
            state = states.get(run_id)
            # A quick run may end before it is cancelled.
            if state != expected and not (kind == "cancelled" and state == "succeeded"):
                name = f"{kind} is {state}"
                wrong[name] = wrong.get(name, 0) + 1
        if wrong:
            found.append(f"wrong ends: {wrong}")
        for what, query in {
            "open attempts": "SELECT count(*) FROM step_attempts WHERE outcome IS NULL",
            "steps that aren't over": "SELECT count(*) FROM steps WHERE state IN "
            "('pending', 'ready', 'running', 'waiting')",
            "steps with two accepted results": "SELECT count(*) FROM (SELECT 1 FROM step_attempts "
            "WHERE outcome IN ('succeeded', 'failed') GROUP BY run_id, node_id "
            "HAVING count(*) > 1) x",
            "gaps in the events": "SELECT count(*) FROM (SELECT 1 FROM run_events GROUP BY run_id "
            "HAVING max(sequence) <> count(*)) x",
            "deadlocks": "SELECT deadlocks FROM pg_stat_database "
            "WHERE datname = current_database()",
        }.items():
            if number := await self.one(query):
                found.append(f"{what}: {number}")
        twice = [op for op, number in self.outside.starts.items() if "/charge" in op and number > 1]
        if twice:
            found.append(f"{len(twice)} effects outside happened twice")
        # Replays the saved events of some runs in the core, and compares every attempt.
        some = self.random.sample(self.submitted, min(300, len(self.submitted)))
        for run_id, kind in some:
            try:
                await self.runs.check(run_id)
            except Exception as error:  # Any difference is the finding.
                found.append(f"{kind} run {run_id} contradicts its events: {type(error).__name__}")
        self.write("checked", replayed=len(some), effects=len(self.outside.starts))
        return found


async def test(options: argparse.Namespace, stack: Stack, kind: type[Test] = Test) -> bool:
    app = create_app(ApiSettings())
    with tempfile.TemporaryDirectory() as folder:
        log = Path(folder) / "executions"
        log.touch()
        async with (
            app.router.lifespan_context(app),
            AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test/api/v1", timeout=60
            ) as http,
        ):
            whole = kind(options, Runs(http, app.state.engine), stack, log)
            try:
                return await whole()
            finally:
                for member in whole.members.values():
                    if member.process.returncode is None:
                        member.process.kill()
                        await member.process.wait()
                await whole.redis.aclose()
                whole.output.close()


def parsed() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Endurance test of the engine")
    parser.add_argument("--minutes", type=float, default=30)
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--share", type=float, default=0.5, help="Of what the machine can do")
    parser.add_argument("--capacity", type=float, default=0, help="Steps per second, if known")
    parser.add_argument("--every", type=float, default=300, help="Seconds between breakdowns")
    parser.add_argument("--faults", default="worker,redis")
    parser.add_argument("--outage", type=float, default=60, help="Seconds that a service is away")
    parser.add_argument("--warm-up", type=float, default=5, help="Minutes, not part of the test")
    parser.add_argument(
        "--cached-steps",
        type=int,
        help="A small cache is soon full, so what grows afterwards is something else",
    )
    parser.add_argument("--seed", type=int, default=20261228)
    parser.add_argument("--output", default="endurance.jsonl")
    return parser.parse_args()


def prepare() -> Stack:
    """Migrate a disposable installation, and let this process know the nodes of the tests."""
    assert PROJECT.startswith("flowforge-test"), "only a disposable project may be broken"
    os.environ.update(
        ENVIRONMENT | {"API_RETRIES_ENABLED": "true", "LOG_LEVEL": "ERROR", "ENGINE_STREAM": STREAM}
    )
    known = NodeRegistry([*map(BUILTIN_TYPES.latest, BUILTIN_TYPES.names), *TYPES])
    for module in (api_runs, api_workflows, sys.modules["engines"]):
        vars(module)["BUILTIN_TYPES"] = known
    stack = Stack()
    stack.compose("down", "--volumes")
    stack.compose("up", "--build", "--wait", "api")
    stack.compose("stop", "api")  # Only its migrations were needed.
    return stack


if __name__ == "__main__":
    chosen = parsed()
    passed = False
    try:
        passed = asyncio.run(test(chosen, prepare()))
    finally:
        Stack().compose("down", "--volumes")
    sys.exit(0 if passed else 1)
