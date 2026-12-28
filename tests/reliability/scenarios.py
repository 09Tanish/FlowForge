"""Breaks one thing at a time under load: R1 to R19 of docs/architecture/reliability-testing.md.

    uv run python tests/reliability/scenarios.py R1 R4 --output scenarios.jsonl
    uv run python tests/reliability/scenarios.py --list

Each scenario has an empty database and new processes, and ends with the assertions A1 to A7. The
durations are options, because the plan asks for up to 10 minutes. Those of the result are measured.
"""

import argparse
import asyncio
import contextlib
import json
import statistics
import sys
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, ClassVar
from uuid import UUID

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "tests" / "integration"), str(ROOT / "tests" / "reliability")]

import asyncpg  # type: ignore[import-untyped]  # noqa: E402
import endurance  # noqa: E402
from conftest import ENVIRONMENT, Stack  # noqa: E402
from engines import chain, workflow  # noqa: E402
from helpers import key, published  # noqa: E402
from nodes import call  # noqa: E402
from outages import Gate  # noqa: E402
from redis.exceptions import RedisError  # noqa: E402
from sqlalchemy import text  # noqa: E402

SECRET = "a-secret-of-the-test-7f3a"
LEASE = 5.0
Scenario = Callable[["Broken"], Awaitable[dict[str, Any]]]


def connect() -> Awaitable[Any]:
    connected: Awaitable[Any] = asyncpg.connect(
        host="127.0.0.1",
        port=int(ENVIRONMENT["POSTGRES_PORT"]),
        user=ENVIRONMENT["POSTGRES_USER"],
        password=ENVIRONMENT["POSTGRES_PASSWORD"],
        database=ENVIRONMENT["POSTGRES_DB"],
    )
    return connected


class Broken(endurance.Test):
    """The load of the endurance test, one breakdown, and what follows from it."""

    all: ClassVar[dict[str, tuple[int, Scenario]]] = {}  # With the number of workers.

    async def __call__(self) -> bool:
        workers, scenario = self.all[self.options.scenario]
        self.options.workers = workers
        # Shorter than in production, so that a scenario doesn't take minutes only to wait.
        self.engine |= {
            "ENGINE_LEASE_SECONDS": str(LEASE),
            "ENGINE_RECONCILE_SECONDS": "10",
            "ENGINE_REDELIVERY_SECONDS": "5",
            "ENGINE_HEARTBEAT_SECONDS": "2",
            "ENGINE_LEADER_SECONDS": "5",
        }
        async with (
            Gate(int(ENVIRONMENT["POSTGRES_PORT"])) as self.postgres_gate,
            Gate(int(ENVIRONMENT["REDIS_PORT"])) as self.redis_gate,
        ):
            self.engine |= {
                "POSTGRES_PORT": str(self.postgres_gate.port),
                "REDIS_PORT": str(self.redis_gate.port),
            }
            async with self.runs.database.begin() as connection:
                await connection.execute(text("TRUNCATE runs, workers CASCADE"))
            await self.redis.flushall()
            for kind, (_, body, *_) in endurance.MIX.items():
                self.workflows[kind] = await published(self.runs.api, body())
            await self.start_all()
            before = await self.small_runs()
            began = time.monotonic()
            problems: list[str] = []
            try:
                measured = await scenario(self)
            except (AssertionError, TimeoutError) as error:
                problems.append(f"{type(error).__name__}: {error}")
                measured = {}
            problems += measured.pop("problems", [])
            if not await self.drain(180):
                problems.append("A1: runs that never ended")
            await asyncio.gather(*self.follow)
            await self.drain(60)
            after = await self.small_runs()
            if after > max(2 * before, 0.5):
                problems.append(f"A6: a small run needs {after:.2f} s, before {before:.2f} s")
            problems += [f"A2 to A4: {one}" for one in await self._correctness()]
            problems += await self.remains()
            for member in self.members.values():
                if member.process.returncode is None:
                    member.process.terminate()
            await asyncio.gather(*(m.process.wait() for m in self.members.values()))
            problems += self.leaked()
        self.write(
            "result",
            scenario=self.options.scenario,
            result="FAIL" if problems else "PASS",
            problems=problems,
            workers=workers,
            runs=len(self.submitted),
            requests_without_answer=self.unclear,
            took=round(time.monotonic() - began, 1),
            small_run_before=round(before, 3),
            small_run_after=round(after, 3),
            commit=endurance.COMMIT,
            **measured,
        )
        return not problems

    # What the scenarios have in common

    async def small_runs(self) -> float:
        """How long a run with five steps takes, from the request to its end. The median of five."""
        durations: list[float] = []
        for _ in range(5):
            answer = await self.runs.api.post(
                f"/workflows/{self.workflows['small-5']}/runs",
                json={"input": {"password": SECRET}},
                headers=key(),
            )
            run_id = answer.json()["id"]
            await self.runs.wait(lambda run_id=run_id: self.runs.has_ended(run_id), 60)  # type: ignore[misc]
            ((duration,),) = await self.runs.rows(
                "SELECT CAST(extract(epoch FROM finished_at - created_at) AS float) FROM runs "
                "WHERE id = :id",
                id=UUID(run_id),
            )
            durations.append(duration)
        return float(statistics.median(durations))

    async def under_load(
        self, breaking: Callable[[], Awaitable[Any]], *, before: float = 10, after: float = 15
    ) -> dict[str, Any]:
        """How long nothing ended after the breakdown was repaired, and how long the backlog was."""
        load = asyncio.create_task(self.arrivals(self.options.rate, time.monotonic() + 10**6))
        await asyncio.sleep(before)
        usual = await self.finished()
        extra = await breaking() or {}
        repaired = time.monotonic()
        ((at,),) = await self.runs.rows("SELECT clock_timestamp()")
        found: dict[str, Any] = {"steps_before": usual}
        while "first_step_after" not in found:
            assert time.monotonic() < repaired + 60, "no step ends any more"
            newer = (
                "SELECT count(*) FROM step_attempts WHERE finished_at > :at AND started_at > :at"
            )
            if await self.one(newer, at=at):
                found["first_step_after"] = round(time.monotonic() - repaired, 2)
            await asyncio.sleep(0.05)
        while await self.open_runs() > 15:
            assert time.monotonic() < repaired + 300, "the backlog doesn't shrink"
            await asyncio.sleep(0.2)
        found["backlog_gone_after"] = round(time.monotonic() - repaired, 2)
        await asyncio.sleep(after)
        load.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await load
        ((lost, latest),) = await self.runs.rows(
            "SELECT count(*), CAST(coalesce(max(extract(epoch FROM finished_at - lease_expires_at))"
            ", 0) AS float) FROM step_attempts WHERE outcome = 'lost'"
        )
        found |= {"lost_attempts": lost, "loss_noticed_after_lease": round(latest, 2)}
        return found | extra

    async def remains(self) -> list[str]:
        found = []
        for what, number in {
            "steps that wait without a time": await self.one(
                "SELECT count(*) FROM steps WHERE state = 'waiting' AND retry_at IS NULL"
            ),
            "messages": await self.redis.xlen(endurance.STREAM),
        }.items():
            if number:
                found.append(f"A5: {number} {what}")
        return found

    def leaked(self) -> list[str]:
        """The input of a run is in no log. Known failures say so without it."""
        outputs = self.outside.path.parent.glob("*.jsonl")
        return [f"A7: {file.name} has the input" for file in outputs if SECRET in file.read_text()]

    def alive(self) -> list[str]:
        """Which processes have ended although nobody asked them to."""
        return [place for place, m in self.members.items() if m.process.returncode is not None]


def scenario(name: str, workers: int = 4) -> Callable[[Scenario], Scenario]:
    def add(run: Scenario) -> Scenario:
        Broken.all[name] = (workers, run)
        return run

    return add


@scenario("R1")
async def a_worker_ends(test: Broken) -> dict[str, Any]:
    async def kill() -> None:
        await test.members["worker-0"].kill()

    found = await test.under_load(kill, after=LEASE + 10)
    await test.start_worker("worker-0")
    if found["loss_noticed_after_lease"] > 2:
        found["problems"] = ["losses were noticed more than 2 s after the lease"]
    return found


@scenario("R2")
async def an_orchestrator_ends(test: Broken) -> dict[str, Any]:
    async def kill() -> None:
        await test.fault_orchestrator()

    return await test.under_load(kill)


@scenario("R3")
async def the_dispatcher_is_interrupted(test: Broken) -> dict[str, Any]:
    async def freeze() -> None:
        member = test.members["orchestrator-a"]
        member.freeze()
        await asyncio.sleep(30)
        member.thaw()

    return await test.under_load(freeze)


async def service_away(test: Broken, service: str) -> dict[str, Any]:
    async def stop() -> dict[str, Any]:
        def logged() -> int:
            return sum(len(member.entries) for member in test.members.values())

        lines = logged()
        await test._stopped(service, test.options.outage)
        return {"outage": test.options.outage, "log_lines_during_outage": logged() - lines}

    found = await test.under_load(stop)
    if ended := test.alive():
        found["problems"] = [f"ended: {ended}"]
    return found


@scenario("R4")
async def postgresql_is_away(test: Broken) -> dict[str, Any]:
    return await service_away(test, "postgres")


@scenario("R5")
async def redis_is_away(test: Broken) -> dict[str, Any]:
    found = await service_away(test, "redis")
    if found["lost_attempts"]:
        found["problems"] = [*found.get("problems", []), "steps were lost because of Redis"]
    return found


@scenario("R6")
async def redis_loses_everything(test: Broken) -> dict[str, Any]:
    async def flush() -> None:
        for _ in range(20):
            await test.redis.flushall()
            await asyncio.sleep(1.5)

    found = await test.under_load(flush)
    if found["lost_attempts"]:
        found["problems"] = ["steps got a second attempt"]
    return found


@scenario("R7")
async def connections_are_used_up(test: Broken) -> dict[str, Any]:
    async def take_all() -> dict[str, Any]:
        taken: list[Any] = []
        until = time.monotonic() + 30
        while time.monotonic() < until:
            try:
                taken.append(await connect())
            except asyncpg.TooManyConnectionsError:
                await asyncio.sleep(0.2)
        for one in taken:
            await one.close()
        return {"taken": len(taken)}

    leaders = "Became the active orchestrator"
    before = sum(member.said(leaders) for member in test.members.values())
    found = await test.under_load(take_all)
    changes = sum(member.said(leaders) for member in test.members.values()) - before
    found["changes_of_the_leader"] = changes
    ended = test.alive()
    if ended or changes:
        found["problems"] = [f"ended: {ended}, changes of the leader: {changes}"]
    return found


@scenario("R8")
async def postgresql_is_slow(test: Broken) -> dict[str, Any]:
    """20, 100 and 500 ms more for each packet."""
    found: dict[str, Any] = {}
    load = asyncio.create_task(test.arrivals(3, time.monotonic() + 10**6))
    for delay in (0.0, 0.02, 0.1, 0.5):
        test.postgres_gate.delay = delay
        await asyncio.sleep(3)
        steps, lost = await test.finished(), await losses(test)
        await asyncio.sleep(20)
        found[f"{delay * 1000:.0f}ms"] = {
            "steps_per_second": round((await test.finished() - steps) / 20, 1),
            "lost": await losses(test) - lost,
        }
    test.postgres_gate.delay = 0
    load.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await load
    if found["20ms"]["lost"] or found["100ms"]["lost"]:
        found["problems"] = ["attempts were lost only because PostgreSQL is slow"]
    return found


async def losses(test: Broken) -> int:
    return int(await test.one("SELECT count(*) FROM step_attempts WHERE outcome = 'lost'"))


@scenario("R10")
async def messages_arrive_twice(test: Broken) -> dict[str, Any]:
    async def copy() -> dict[str, Any]:
        redis: Any = test.redis
        copies, last, until = 0, "-", time.monotonic() + 20
        while time.monotonic() < until:
            with contextlib.suppress(RedisError):
                for number, message in await redis.xrange(endurance.STREAM, last):
                    last = "(" + number.decode()
                    for _ in range(test.random.randint(1, 20)):
                        await redis.xadd(endurance.STREAM, message)
                        copies += 1
            # Not the copies too. That would never end.
            newest = await redis.xrevrange(endurance.STREAM, count=1)
            last = "(" + newest[0][0].decode() if newest else last
            await asyncio.sleep(0.2)
        return {"copies": copies}

    return await test.under_load(copy)


@scenario("R11")
async def messages_arrive_late(test: Broken) -> dict[str, Any]:
    async def hold() -> None:
        test.redis_gate.freeze()
        await asyncio.sleep(2 * LEASE)
        test.redis_gate.open()

    return await test.under_load(hold)


@scenario("R13")
async def workers_stand_still(test: Broken) -> dict[str, Any]:
    async def freeze() -> None:
        workers = [m for place, m in test.members.items() if place.startswith("worker")]
        for worker in workers:
            worker.freeze()
        await asyncio.sleep(3 * LEASE)
        for worker in workers:
            worker.thaw()

    found = await test.under_load(freeze)
    # A frozen worker may hold the lock of a run. PostgreSQL ends its transaction after 10 s.
    log = await asyncio.to_thread(test.stack.compose, "logs", "postgres")
    found["transactions_ended"] = log.count("due to idle-in-transaction timeout")
    found["each_loss_noticed_after"] = [
        round(seconds, 2)
        for (seconds,) in await test.runs.rows(
            "SELECT CAST(extract(epoch FROM finished_at - lease_expires_at) AS float) "
            "FROM step_attempts WHERE outcome = 'lost' ORDER BY 1"
        )
    ]
    if found["loss_noticed_after_lease"] > 2:
        found["problems"] = ["losses were noticed more than 2 s after the lease"]
    return found


@scenario("R14")
async def workers_crash_again_and_again(test: Broken) -> dict[str, Any]:
    """With more work than can be done, so that the throughput can be compared."""

    async def speed(seconds: float) -> float:
        begun, steps = time.monotonic(), await test.finished()
        while time.monotonic() < begun + seconds:
            while await test.open_runs() < 100:
                await asyncio.gather(*(test.submit("small-12") for _ in range(50)))
            await asyncio.sleep(0.5)
        return (await test.finished() - steps) / (time.monotonic() - begun)

    undisturbed = await speed(30)
    crashes = 0

    async def crash() -> None:
        nonlocal crashes
        while True:
            await asyncio.sleep(5)
            await test.fault_worker()
            crashes += 1

    crashing = asyncio.create_task(crash())
    disturbed = await speed(test.options.outage)
    crashing.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await crashing
    for number in range(test.options.workers):
        if test.members[f"worker-{number}"].process.returncode is not None:
            await test.start_worker(f"worker-{number}")
    found: dict[str, Any] = {
        "undisturbed": round(undisturbed, 1),
        "disturbed": round(disturbed, 1),
        "crashes": crashes,
        "seconds": test.options.outage,
        "lost_attempts": await losses(test),
    }
    if disturbed < undisturbed / 2:
        found["problems"] = ["less than half of the undisturbed throughput"]
    return found


@scenario("R15")
async def everything_is_full(test: Broken) -> dict[str, Any]:
    """1,000 active runs and 5,000 that wait. They start in the order of their creation."""
    body = chain(1)
    workflow_id = await published(test.runs.api, body)
    ids: list[str] = []
    for _ in range(120):
        answers = await asyncio.gather(
            *(
                test.runs.api.post(f"/workflows/{workflow_id}/runs", json={}, headers=key())
                for _ in range(50)
            )
        )
        ids += [answer.json()["id"] for answer in answers]
    left = await test.open_runs()
    while not await test.drain(60):  # How long 12,000 steps take depends on the machine.
        before, left = left, await test.open_runs()
        assert left < before, "runs were forgotten: none has ended for a minute"
    ((active, late),) = await test.runs.rows(
        # How far a run started after one that was created later, at most.
        "SELECT (SELECT max(n) FROM (SELECT sum(d) OVER (ORDER BY at, d DESC) AS n FROM ("
        "SELECT started_at AS at, 1 AS d FROM runs WHERE started_at IS NOT NULL UNION ALL "
        "SELECT finished_at, -1 FROM runs WHERE started_at IS NOT NULL) x) y), "
        "(SELECT CAST(max(extract(epoch FROM started_at - soonest)) AS float) FROM ("
        "SELECT started_at, min(started_at) OVER (ORDER BY created_at DESC, id DESC) AS soonest "
        "FROM runs WHERE started_at IS NOT NULL) z)"
    )
    found = {
        "created": len(ids),
        "most_active": int(active),
        "out_of_order_seconds": round(late, 3),
    }
    if active > 1000 or late > 1:
        found["problems"] = ["too many at once, or not in the order of their creation"]
    return found


@scenario("R16")
async def handlers_hang(test: Broken) -> dict[str, Any]:
    """A quarter of all steps never ends. Their workers restart, and the others go on."""
    hanging = await published(
        test.runs.api,
        workflow(call("hang", "hang", "hang", "hang", "hang"), edges=["start hang"])
        | {"metadata": {}},
    )

    async def hang() -> dict[str, Any]:
        restarts = 0
        until = time.monotonic() + 40
        while time.monotonic() < until:  # What Docker does in an installation.
            # A worker only ends when all of its places are taken. So there must be enough of them.
            await test.runs.api.post(f"/workflows/{hanging}/runs", json={}, headers=key())
            for place in test.alive():
                await test.start_worker(place)
                restarts += 1
            await asyncio.sleep(0.5)
        while test.alive():  # The last ones may end now.
            await test.start_worker(test.alive()[0])
            restarts += 1
        return {"restarts": restarts}

    test.engine["ENGINE_STEP_TIMEOUT_SECONDS"] = "3"
    for number in range(test.options.workers):
        await test.members[f"worker-{number}"].stop()
        await test.start_worker(f"worker-{number}")
    found = await test.under_load(hang)
    ends = dict(
        await test.runs.rows(
            "SELECT state, count(*) FROM runs WHERE workflow_id = :id GROUP BY 1", id=UUID(hanging)
        )
    )
    found["hanging_runs"] = ends
    if set(ends) != {"failed"} or not found["restarts"]:
        found["problems"] = ["the runs with hanging nodes should fail, and workers should restart"]
    return found


@scenario("R18")
async def everything_is_cancelled(test: Broken) -> dict[str, Any]:
    """1,000 running runs within 5 seconds."""
    workflow_id = await published(test.runs.api, chain(200))
    ids: list[str] = []
    for _ in range(20):
        answers = await asyncio.gather(
            *(
                test.runs.api.post(f"/workflows/{workflow_id}/runs", json={}, headers=key())
                for _ in range(50)
            )
        )
        ids += [answer.json()["id"] for answer in answers]

    async def all_run() -> bool:
        return bool(await test.one("SELECT count(*) = 0 FROM runs WHERE state = 'pending'"))

    await test.runs.wait(all_run, 300)  # Only the preparation: how long depends on the machine.
    began = time.monotonic()
    gate = asyncio.Semaphore(20)

    async def cancel(run_id: str) -> int:
        async with gate:
            return (await test.runs.api.post(f"/runs/{run_id}/cancel")).status_code

    codes = await asyncio.gather(*map(cancel, ids))
    asked = time.monotonic() - began
    assert await test.drain(30), "some go on"
    ended = time.monotonic() - began
    afterwards = await test.one(
        "SELECT count(*) FROM step_attempts a JOIN runs r ON r.id = a.run_id "
        "WHERE r.state = 'cancelled' AND a.started_at > r.finished_at"
    )
    found: dict[str, Any] = {
        "cancelled": codes.count(200),
        "asked_seconds": round(asked, 2),
        "ended_seconds": round(ended, 2),
        "begun_afterwards": afterwards,
    }
    problems = []
    if codes.count(200) != len(ids) or afterwards:
        problems.append("not all were cancelled, or a step began afterwards")
    if ended > 10:
        problems.append("it took more than 10 s")
    return found | {"problems": problems}


@scenario("R19", workers=8)
async def everybody_wants_the_same_run(test: Broken) -> dict[str, Any]:
    """Somebody locks a run with 1,000 steps for 9 s again and again. Small runs go on beside it."""
    large = await test.runs.submit(endurance.wide(1000))
    small: list[str] = []

    async def lock() -> None:
        connection = await connect()
        try:
            for _ in range(3):
                async with connection.transaction():
                    await connection.execute(
                        "SELECT 1 FROM runs WHERE id = $1 FOR UPDATE", UUID(large)
                    )
                    await asyncio.sleep(9)
                await asyncio.sleep(0.2)
        finally:
            await connection.close()

    await asyncio.sleep(1)
    locking = asyncio.create_task(lock())
    while not locking.done():
        answer = await test.runs.api.post(
            f"/workflows/{test.workflows['small-5']}/runs", json={}, headers=key()
        )
        small.append(answer.json()["id"])
        await asyncio.sleep(0.2)
    await locking
    assert await test.drain(120), "runs remain"
    waits = [
        row[0]
        for row in await test.runs.rows(
            "SELECT CAST(extract(epoch FROM finished_at - created_at) AS float) FROM runs "
            "WHERE CAST(id AS text) = ANY(:ids) ORDER BY 1",
            ids=small,
        )
    ]
    found: dict[str, Any] = {
        "small_runs": len(waits),
        "p50": round(statistics.median(waits), 2),
        "p99": round(waits[int(len(waits) * 0.99) - 1], 2),
        "max": round(waits[-1], 2),
    }
    if found["p99"] > 1:
        found["problems"] = ["small runs beside it need more than 1 s (decision 0015 is open)"]
    return found


def parsed() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Breaks one thing at a time")
    parser.add_argument("scenarios", nargs="*", help="Such as R1 R4. All without any.")
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--outage", type=float, default=60, help="Seconds, for R4, R5 and R14")
    parser.add_argument("--rate", type=float, default=30, help="Steps per second")
    parser.add_argument("--seed", type=int, default=20261228)
    parser.add_argument("--output", default="scenarios.jsonl")
    return parser.parse_args()


async def main(options: argparse.Namespace, stack: Stack) -> bool:
    results = {}
    everything = Path(options.output).open("w")  # noqa: SIM115, ASYNC230 - closed below
    for name in options.scenarios or Broken.all:
        one = argparse.Namespace(**vars(options) | {"scenario": name, "workers": 0})
        one.output = f"{options.output}.part"
        results[name] = await endurance.test(one, stack, Broken)
        everything.write(Path(one.output).read_text())  # noqa: ASYNC240 - nothing else runs
        everything.flush()
        Path(one.output).unlink()  # noqa: ASYNC240
    everything.close()
    print(json.dumps({"results": {n: "PASS" if ok else "FAIL" for n, ok in results.items()}}))
    return all(results.values())


if __name__ == "__main__":
    chosen = parsed()
    if chosen.list:
        for name, (_, run) in Broken.all.items():
            print(name, run.__name__.replace("_", " "))
        sys.exit()
    passed = False
    try:
        passed = asyncio.run(main(chosen, endurance.prepare()))
    finally:
        Stack().compose("down", "--volumes")
    sys.exit(0 if passed else 1)
