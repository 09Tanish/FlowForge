"""Breaks things while every process measures itself. Prints PASS or FAIL for each promise.

    uv run python tests/benchmarks/monitoring_failures.py [NAMES...]

Names: postgres, redis, worker, orchestrator, restart, readers, silent, port. Each time an API, two
orchestrators and four workers run as processes of their own, and somebody reads the metrics of all
of them four times a second. A lease lasts 5 seconds instead of 30, so that nobody waits for long.
It ends with 1 if anything failed.
"""

import asyncio
import json
import signal
import socket
import statistics
import sys
import tempfile
import threading
import time
import traceback
from collections import Counter
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass
from http.client import HTTPException
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx
from monitoring import FINISHED, FIRST_PORT, Process, answers, execute, scrape, series, with_stack

from conftest import Stack  # isort: skip
from engine import shape  # isort: skip
from engines import Runs  # isort: skip
from helpers import published, start  # isort: skip

RUNS, STEPS = 60, 20
OUTAGE_SECONDS = 8
AT_ONCE = 20
API_ADDRESS = FIRST_PORT + 30
SETTINGS = {
    "LOG_LEVEL": "INFO",
    "HANDLER_SECONDS": "0.05",
    "ENGINE_LEASE_SECONDS": "5",
    "ENGINE_HEARTBEAT_SECONDS": "1",
    "ENGINE_LEADER_SECONDS": "2",
    "ENGINE_RECONCILE_SECONDS": "5",
    "ENGINE_REDELIVERY_SECONDS": "2",
    "API_PORT": str(API_ADDRESS),
}
failed: list[str] = []


@dataclass
class Look:
    """What one GET /metrics said."""

    member: str
    at: float
    seconds: float
    values: dict[str, float] | None  # None if there was no answer.


class Member:
    """A place where a process runs. Its successor has the same port and the same log."""

    def __init__(self, name: str, number: int, folder: Path) -> None:
        self.name = name
        self.port = FIRST_PORT + number
        self.log = folder / f"{name}.jsonl"
        self.is_expected = False  # To answer.
        self.start()

    def start(self) -> None:
        with self.log.open("ab") as output:
            role = self.name.split("-")[0]
            self.process = Process(role, self.port, output, **SETTINGS)

    def end(self, number: signal.Signals) -> int:
        self.is_expected = False
        self.process.process.send_signal(number)
        return self.process.process.wait()

    async def answers(self, seconds: float = 30) -> dict[str, float]:
        async with asyncio.timeout(seconds):
            while True:
                try:
                    _, text = await asyncio.to_thread(scrape, self.port)
                except (OSError, HTTPException):
                    self.process.check()
                    await asyncio.sleep(0.05)
                else:
                    self.is_expected = True
                    return series(text)


class Place:
    """Everything that a scenario can break, and what was seen meanwhile."""

    def __init__(self, name: str, runs: Runs, stack: Stack, folder: Path) -> None:
        self.name = name
        self.runs = runs
        self.stack = stack
        names = ["api", "orchestrator-1", "orchestrator-2", *(f"worker-{n}" for n in range(1, 5))]
        self.members = {name: Member(name, n, folder) for n, name in enumerate(names)}
        self.looks: list[Look] = []
        self._stopping = threading.Event()
        self._thread = threading.Thread(target=self._look, daemon=True)

    def _look(self) -> None:
        while not self._stopping.wait(0.25):
            for member in self.members.values():
                if not member.is_expected:
                    continue
                begun = time.monotonic()
                try:
                    seconds, text = scrape(member.port)
                    values = series(text)
                except (OSError, HTTPException):
                    seconds, values = time.monotonic() - begun, None
                # Ending one of them and looking at it can cross.
                if values is not None or member.is_expected:
                    self.looks.append(Look(member.name, begun, seconds, values))

    async def begin(self) -> None:
        for member in self.members.values():
            await member.answers()
        self._thread.start()

    def end(self) -> None:
        self._stopping.set()
        if self._thread.ident:
            self._thread.join()
        for member in self.members.values():
            if member.process.process.poll() is None:
                member.end(signal.SIGKILL)

    def judge(self, passed: bool, promise: str, numbers: object = "") -> None:
        print("PASS" if passed else "FAIL", f"{self.name}: {promise}. {numbers}", flush=True)
        if not passed:
            failed.append(f"{self.name}: {promise}")

    async def rows(self, query: str, **values: Any) -> list[tuple[Any, ...]]:
        """Also shortly after PostgreSQL was away."""
        async with asyncio.timeout(60):
            while True:
                try:
                    return await self.runs.rows(query, **values)
                except Exception:
                    await asyncio.sleep(0.1)

    def judge_outage(self, dependency: str, since: float, until: float) -> None:
        name = f'flowforge_dependency_up{{dependency="{dependency}"}}'
        unused = []
        for member in self.members:
            seen = [(look.at, look.values.get(name)) for look in self._answers(member)]
            if (
                dependency == "redis"
                and "orch" in member
                and not any(up is not None for _, up in seen)
            ):
                unused.append(member)  # Only the active one uses Redis.
                continue
            down = [at for at, up in seen if up == 0 and since <= at <= until]
            last = seen[-1][1] if seen else None
            after = f"after {down[0] - since:.1f} s" if down else "never"
            self.judge(
                bool(down) and last == 1,
                f"{member} says that {dependency} is away, and that it is back",
                f"0 {after}, at the end {last}",
            )
        self.judge(len(unused) < 2, f"an orchestrator used {dependency}", f"not: {unused}")

    def _answers(self, member: str) -> list[Any]:
        return [look for look in self.looks if look.member == member and look.values is not None]

    def leaders(self) -> list[str]:
        """Who says at the end that it is the active orchestrator."""
        members = [m for m in self.members.values() if m.is_expected and "orch" in m.name]
        return [m.name for m in members if series(scrape(m.port)[1]).get("flowforge_leader") == 1]


# What goes wrong. Each begins in the middle of the work.


async def stop_service(place: Place, service: str) -> None:
    since = time.monotonic()
    await asyncio.to_thread(place.stack.compose, "stop", "--timeout", "2", service)
    await asyncio.sleep(OUTAGE_SECONDS)
    until = time.monotonic()
    await asyncio.to_thread(place.stack.compose, "up", "--wait", "--no-deps", service)
    await finished(place)
    await asyncio.sleep(3)  # Everybody has used it again.
    place.judge_outage(service, since, until)


async def postgres(place: Place) -> None:
    await stop_service(place, "postgres")


async def redis(place: Place) -> None:
    await stop_service(place, "redis")


async def worker(place: Place) -> None:
    place.members["worker-1"].end(signal.SIGKILL)
    await finished(place)
    ((lost,),) = await place.rows("SELECT count(*) FROM step_attempts WHERE outcome = 'lost'")
    place.judge(lost > 0, "the worker had steps when it was killed", f"{lost} lost attempts")


async def orchestrator(place: Place) -> None:
    before = place.leaders()
    place.judge(len(before) == 1, "exactly one orchestrator says that it is active", before)
    active = before[0] if before else "orchestrator-1"
    place.members[active].end(signal.SIGKILL)
    await finished(place)
    after = place.leaders()
    place.judge(len(after) == 1 and after != before, "the standby says that it took over", after)


async def restart(place: Place) -> None:
    for name in ("worker-1", "orchestrator-1", "api"):
        member = place.members[name]
        begun = time.monotonic()
        code = await asyncio.to_thread(member.end, signal.SIGTERM)
        took = time.monotonic() - begun
        # uvicorn ends with the signal that it got.
        place.judge(code in (0, -signal.SIGTERM) and took < 16, f"{name} stops", f"{took:.1f} s")
        member.start()
        begun = time.monotonic()
        await member.answers()
        place.judge(True, f"{name} answers again", f"after {time.monotonic() - begun:.1f} s")
    await finished(place)


async def readers(place: Place) -> None:
    ports = [member.port for member in place.members.values()]
    took: list[float] = []
    errors = 0
    for _ in range(10):
        results = await asyncio.gather(
            *(asyncio.to_thread(scrape, port) for port in ports for _ in range(AT_ONCE)),
            return_exceptions=True,
        )
        for result in results:
            if isinstance(result, BaseException):
                errors += 1
            else:
                took.append(result[0])
    await finished(place)
    longest = max(took, default=0)
    place.judge(
        errors == 0 and longest < 5,
        f"{AT_ONCE} readers of each process at once get an answer, ten times",
        f"{errors} errors, median {statistics.median(took) * 1000:.0f} ms, longest "
        f"{longest * 1000:.0f} ms, {len(took)} answers",
    )


async def silent(place: Place) -> None:
    """Readers that connect and then say nothing, or stop in the middle of their request."""
    threads = "flowforge_process_threads"
    member = place.members["worker-1"]
    before = (await member.answers())[threads]
    begun = time.monotonic()
    hanging = []
    for number in range(AT_ONCE):
        connection = await asyncio.to_thread(
            socket.create_connection, ("127.0.0.1", member.port), 15
        )
        if number % 2:
            connection.sendall(b"GET /metrics HTTP/1.1\r\nHost:")
        hanging.append(connection)
    took = [(await asyncio.to_thread(scrape, member.port))[0] for _ in range(20)]
    place.judge(
        max(took) < 1, "others are answered meanwhile", f"longest {max(took) * 1000:.0f} ms"
    )

    def cut_off(connection: socket.socket) -> bool:
        with connection:
            try:
                return connection.recv(1000) == b"" or not connection.recv(1000)
            except ConnectionError:
                return True
            except TimeoutError:
                return False

    ends = await asyncio.gather(*(asyncio.to_thread(cut_off, one) for one in hanging))
    place.judge(
        all(ends), "they are cut off", f"{sum(ends)} within {time.monotonic() - begun:.1f} s"
    )
    await finished(place)
    after = (await member.answers())[threads]
    place.judge(after <= before + 5, "no threads are left", f"{before:.0f} before, {after:.0f} now")


async def port(place: Place) -> None:
    """Somebody else has the port of a worker, and it works all the same."""
    member = place.members["worker-1"]
    await asyncio.to_thread(member.end, signal.SIGTERM)
    with socket.create_server(("127.0.0.1", member.port)):
        old = {i for (i,) in await place.rows("SELECT id FROM workers")}
        member.start()
        await finished(place)
        new = {i for (i,) in await place.rows("SELECT id FROM workers")} - old
        ((steps,),) = await place.rows(
            "SELECT count(*) FROM step_attempts WHERE lease_owner = ANY(:i)", i=list(new)
        )
        member.process.check()
        place.judge(steps > 0, "the worker without its port executes steps", steps)
        said = sum(
            "Metrics are not available" in line for line in member.log.read_text().split("\n")
        )
        place.judge(said == 1, "it says so once", said)


SCENARIOS: dict[str, Callable[[Place], Awaitable[None]]] = {
    f.__name__: f for f in (postgres, redis, worker, orchestrator, restart, readers, silent, port)
}


async def finished(place: Place) -> None:
    async with asyncio.timeout(180):
        while await place.rows("SELECT 1 FROM runs WHERE finished_at IS NULL LIMIT 1"):  # noqa: ASYNC110
            await asyncio.sleep(0.2)


async def use_api(address: str) -> None:
    """Somebody uses the API all the time. It notices an outage only when it is used."""
    async with httpx.AsyncClient(base_url=address, timeout=10, trust_env=False) as client:
        while True:
            for path in ("/ready", "/runs"):
                with suppress(httpx.HTTPError):
                    await client.get(path)
            await asyncio.sleep(0.3)


async def play(name: str, runs: Runs, stack: Stack) -> None:
    await runs.rows("TRUNCATE runs, workers CASCADE")
    workflow_id = await published(runs.api, shape("linear", STEPS))
    with tempfile.TemporaryDirectory() as folder:
        place = Place(name, runs, stack, Path(folder))
        address = f"http://127.0.0.1:{API_ADDRESS}/api/v1"
        using = asyncio.create_task(use_api(address))
        try:
            await place.begin()
            async with httpx.AsyncClient(base_url=address, trust_env=False) as client:
                await answers(client)
            ids = [(await start(runs.api, workflow_id))["id"] for _ in range(RUNS)]
            done = "SELECT count(*) FROM step_attempts WHERE outcome = 'succeeded'"
            while (await place.rows(done))[0][0] < 100:  # noqa: ASYNC110
                await asyncio.sleep(0.05)
            await SCENARIOS[name](place)
            await check_runs(place, ids)
            check_answers(place)
        finally:
            using.cancel()
            place.end()
        check_logs(place)


async def check_runs(place: Place, ids: list[str]) -> None:
    keys = [UUID(run_id) for run_id in ids]
    ends = Counter()
    for run_id in ids:  # Also checks the history of each: engines.py
        ends[await place.runs.finish(run_id)] += 1
    place.judge(ends == {"succeeded": RUNS}, "every run ends correctly", dict(ends))
    ((accepted, different, repeated),) = await place.rows(
        "SELECT count(*) FILTER (WHERE outcome = 'succeeded'), "
        "count(DISTINCT (run_id, node_id)) FILTER (WHERE outcome = 'succeeded'), "
        "count(*) FILTER (WHERE attempt > 1) FROM step_attempts WHERE run_id = ANY(:i)",
        i=keys,
    )
    place.judge(
        accepted == different == RUNS * STEPS,
        "exactly one accepted result for each step",
        f"{accepted} results, {different} steps, {repeated} repeated attempts",
    )
    counted = 0.0
    for member in place.members.values():
        if member.is_expected:
            values = series((await asyncio.to_thread(scrape, member.port))[1])
            counted += sum(
                number
                for name, number in values.items()
                if name.startswith(FINISHED) and 'state="succeeded"' in name
            )
    # Not judged: a process that ends takes what it counted with it.
    print(f"     {place.name}: the processes that run now have counted {counted:.0f} steps")


def check_answers(place: Place) -> None:
    missing = [look for look in place.looks if look.values is None]
    took = [look.seconds for look in place.looks]
    names = Counter(look.member for look in missing)
    place.judge(
        not missing and len(took) > 0,
        "/metrics always answers",
        f"{len(took)} times, {len(missing)} without an answer {dict(names)}, longest "
        f"{max(took, default=0) * 1000:.0f} ms",
    )


def check_logs(place: Place) -> None:
    wrong: Counter[str] = Counter()
    problems: Counter[str] = Counter()
    for member in place.members.values():
        for line in member.log.read_text().splitlines():
            try:
                entry = json.loads(line)
            except ValueError:
                wrong[f"not JSON: {line[:80]}"] += 1
                continue
            if entry["level"] in ("INFO", "DEBUG"):
                continue
            problems[entry["message"]] += 1
            is_ours = entry["logger"] == "flowforge_shared.metrics"
            expected = place.name == "port" and entry["message"] == "Metrics are not available"
            if (is_ours and not expected) or entry["message"] == "Uncaught error":
                wrong[f"{entry['message']} {entry.get('metric', '')}"] += 1
    place.judge(not wrong, "nothing in the logs comes from measuring", dict(wrong))
    print(f"     {place.name}: other warnings and errors: {dict(problems)}")


async def scenarios(runs: Runs, stack: Stack) -> None:
    for name in sys.argv[1:] or SCENARIOS:
        try:
            await play(name, runs, stack)
        except Exception as error:
            where = traceback.extract_tb(error.__traceback__)
            own = [f"{f.name}:{f.lineno}" for f in where if f.filename.endswith("failures.py")]
            print(f"FAIL {name}: it broke off. {type(error).__name__} {error} {own}", flush=True)
            failed.append(name)


if __name__ == "__main__":
    assert set(sys.argv[1:]) <= set(SCENARIOS), f"Choose from {', '.join(SCENARIOS)}"
    with_stack(lambda stack: execute(lambda runs: scenarios(runs, stack)))
    print(f"{len(failed)} FAILED" if failed else "Everything PASSED")
    sys.exit(bool(failed))
