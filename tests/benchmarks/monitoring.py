"""Measures what the metrics cost: the same work without METRICS_PORT and with it, in turn.

    uv run python tests/benchmarks/monitoring.py engine results.jsonl [--minutes 50]
    uv run python tests/benchmarks/monitoring.py api results.jsonl [--minutes 50]
    uv run python tests/benchmarks/monitoring.py endpoint results.jsonl
    uv run python tests/benchmarks/monitoring_report.py results.jsonl

Each command adds to the file. Start it again to continue: only complete rounds count, and it says
when none is missing. --minutes begins no new round after this time, so that a long series can be
measured in parts.

Variants, for --variants: "off" and "control" have no port. The difference of these two is what the
method itself can't tell apart. "before" is the release in the folder BEFORE, with its own .venv.
"15" is read every 15 seconds, as Prometheus does, and "1x20" every second by 20 readers at once.

The processes are the real ones, and everything is measured from outside: by PostgreSQL and Linux.
"""

import argparse
import asyncio
import itertools
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from typing import Any
from uuid import UUID

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(ROOT / "tests" / "integration")]

import httpx  # noqa: E402
import load  # noqa: E402
import scaling  # noqa: E402
from conftest import ENVIRONMENT, SLOT, Stack  # noqa: E402
from engine import shape  # noqa: E402
from engines import Runs  # noqa: E402
from helpers import key, published, start  # noqa: E402
from redis.asyncio import Redis  # noqa: E402

FIRST_PORT = 20_000 + 50 * SLOT
FINISHED = 'flowforge_steps_finished_total{node_type="'


@dataclass(frozen=True)
class Cell:
    """One line of the table: a load of scaling.py, and how often it is repeated."""

    load: str
    workers: int
    rounds: int
    batches: int  # In the same processes, one after the other. Long measurements differ less.
    warm_up: tuple[int, int]  # Runs and steps of the same shape, which don't count.


CELLS = (
    Cell("one fan-out of 1000", 1, 40, 2, (1, 250)),
    Cell("one fan-out of 1000", 4, 80, 2, (1, 250)),
    Cell("40 fan-outs of 25", 1, 80, 2, (10, 25)),
    Cell("40 fan-outs of 25", 4, 40, 3, (16, 25)),
    Cell("100 chains of 10", 4, 40, 3, (20, 10)),
    Cell("40 chains of 10, 100 ms each", 4, 40, 3, (16, 5)),
)
# Name, requests at once, and how many are measured. Every part needs several full garbage
# collections, of 60 ms each. Runs are started last, because they make the operations slower.
REQUESTS = (
    ("GET run", 1, 4000),
    ("GET run", 10, 8000),
    ("GET operations", 1, 4000),
    ("GET operations", 10, 8000),
    ("POST run", 1, 1600),
    ("POST run", 10, 3200),
)
API_ROUNDS = 24
Call = Callable[[httpx.AsyncClient], Awaitable[httpx.Response]]
SESSION = time.strftime("%Y-%m-%dT%H:%M:%S")


# Processes and their numbers


class Process(load.Engine):
    """One process of FlowForge, and its port for metrics, if it has one."""

    process: subprocess.Popen[bytes]  # type: ignore[assignment]

    def __init__(
        self, role: str, port: int | None, output: Any, *, before: bool = False, **settings: str
    ) -> None:
        self.role = role
        self.port = port
        environment = {
            **os.environ,
            "LOG_LEVEL": "ERROR",
            "HANDLER_SECONDS": "0",
            "ENGINE_ROLE": role,
            "METRICS_PORT": str(port or ""),
            **settings,
        }
        root = Path(os.environ["BEFORE"]).resolve() if before else ROOT
        command = ["-m", "flowforge_api"] if role == "api" else [str(HERE / "working_engine.py")]
        super().__init__(
            subprocess.Popen(  # type: ignore[arg-type]
                [str(root / ".venv" / "bin" / "python"), *command],
                env=environment,
                cwd=root,
                stdout=output,
                stderr=subprocess.STDOUT,
            )
        )

    def mib(self) -> float:
        """The most memory that it ever used."""
        status = Path(f"/proc/{self.process.pid}/status").read_text()
        return int(status.split("VmHWM:")[1].split()[0]) / 1024

    def check(self) -> None:
        assert self.process.poll() is None, f"A process ({self.role}) has ended"


def scrape(port: int) -> tuple[float, str]:
    """How long GET /metrics took, and the answer."""
    begun = time.perf_counter()
    connection = HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        connection.request("GET", "/metrics")
        answer = connection.getresponse()
        text = answer.read().decode()
    finally:
        connection.close()
    if answer.status != 200:
        raise HTTPException(answer.status)
    return time.perf_counter() - begun, text


def series(text: str) -> dict[str, float]:
    """Each series with its number."""
    lines = (line.rpartition(" ") for line in text.splitlines() if line and line[0] != "#")
    return {name: float(value) for name, _, value in lines}


class Readers:
    """Read every port regularly, each reader from a thread of its own."""

    def __init__(self, ports: list[int], every: float, at_once: int) -> None:
        self.seconds: list[float] = []
        self.errors = 0
        self._every = every
        self._stopping = threading.Event()
        self._begun = time.monotonic()
        self._threads = [
            threading.Thread(target=self._read, args=(port,), daemon=True)
            for port in ports
            for _ in range(at_once)
        ]

    def __enter__(self) -> "Readers":
        for thread in self._threads:
            thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._stopping.set()
        for thread in self._threads:
            thread.join(15)

    def _read(self, port: int) -> None:
        # The first time after half of the pause, so that a short measurement has its share.
        for number in itertools.count():
            due = self._begun + (number + 0.5) * self._every
            if self._stopping.wait(max(0.0, due - time.monotonic())):
                return
            try:
                self.seconds.append(scrape(port)[0])
            except (OSError, HTTPException):
                self.errors += 1


def readers_of(variant: str, ports: list[int]) -> Readers:
    if variant in ("off", "before", "control"):
        return Readers([], 1, 1)
    every, _, at_once = variant.partition("x")
    return Readers(ports, float(every), int(at_once or 1))


def describe_scrapes(readers: Readers, processes: list[Process]) -> dict[str, Any]:
    """What the readers saw, and a last look at each process."""
    measured: dict[str, Any] = {"scrape_ms": cuts(readers.seconds), "scrape_errors": readers.errors}
    if any(process.port for process in processes):
        texts = {}
        for number, process in enumerate(processes):
            if process.port:
                texts[f"{process.role} {number}"] = scrape(process.port)[1]
        found = {name: series(text) for name, text in texts.items()}
        measured["series"] = {name: len(one) for name, one in found.items()}
        measured["scrape_bytes"] = {name: len(text) for name, text in texts.items()}
        # Proof that it was really measured, and correctly: compare with PostgreSQL.
        measured["counted_steps"] = sum(
            number
            for one in found.values()
            for name, number in one.items()
            if name.startswith(FINISHED) and 'state="succeeded"' in name
        )
    return measured


def cuts(seconds: list[float]) -> list[float]:
    """Median, P95, P99 and the longest in milliseconds."""
    return [*scaling.cuts(seconds), max(seconds) * 1000] if seconds else []


# The engine


def ports_for(variant: str, number: int) -> list[int | None]:
    off = variant in ("off", "before", "control")
    return [None if off else FIRST_PORT + i for i in range(number)]


async def activate(runs: Runs, ids: list[UUID]) -> None:
    """All runs of a batch begin at the same moment."""
    await runs.rows(
        "UPDATE /* benchmark */ runs SET state = 'pending', finished_at = NULL WHERE id = ANY(:i)",
        i=ids,
    )


async def ended(runs: Runs, ids: list[UUID], processes: list[Process]) -> None:
    query = "SELECT /* benchmark */ 1 FROM runs WHERE id = ANY(:i) AND finished_at IS NULL LIMIT 1"
    while await runs.rows(query, i=ids):
        for process in processes:
            process.check()
        await asyncio.sleep(0.1)


async def ready(runs: Runs, processes: list[Process]) -> None:
    """Every worker has reported that it takes steps. The warm-up shows it for the orchestrator."""
    workers = sum(process.role == "worker" for process in processes)
    query = "SELECT count(*) FROM workers WHERE state = 'healthy'"
    async with asyncio.timeout(60):
        while await runs.rows(query) != [(workers,)]:
            for process in processes:
                process.check()
            await asyncio.sleep(0.1)


async def prepare(runs: Runs, workflow_id: str, amount: int) -> list[UUID]:
    """Create runs that wait: no engine looks at a cancelled one."""
    ids = [UUID((await start(runs.api, workflow_id))["id"]) for _ in range(amount)]
    await runs.rows(
        "UPDATE runs SET state = 'cancelled', finished_at = now() WHERE id = ANY(:i)", i=ids
    )
    return ids


async def measure_engine(
    runs: Runs, redis: Redis, cell: Cell, variant: str, *, tiny: bool
) -> dict[str, Any]:
    amount, kind, size, seconds = scaling.LOADS[cell.load]
    warm_amount, warm_size = cell.warm_up
    batches = cell.batches
    if tiny:
        amount, size, batches = -(-amount // 20), min(size, 50), 2
        warm_amount, warm_size = 1, 10
    await runs.rows("TRUNCATE runs, workers CASCADE")
    await redis.flushall()
    warm = await prepare(runs, await published(runs.api, shape(kind, warm_size)), warm_amount)
    workflow_id = await published(runs.api, shape(kind, size))
    all_ids = [await prepare(runs, workflow_id, amount) for _ in range(batches)]
    # Neither should come by chance in the middle of one of the variants.
    await runs.rows("VACUUM (ANALYZE) runs, steps, step_attempts, run_events, step_outputs")
    await runs.rows("CHECKPOINT")
    roles = ["orchestrator", *["worker"] * cell.workers]
    processes: list[Process] = []
    with tempfile.TemporaryFile() as output:
        try:
            for role, port in zip(roles, ports_for(variant, len(roles)), strict=True):
                processes.append(
                    Process(
                        role,
                        port,
                        output,
                        before=variant == "before",
                        HANDLER_SECONDS=str(seconds),
                    )
                )
            await ready(runs, processes)
            await activate(runs, warm)
            await ended(runs, warm, processes)
            ports = [process.port for process in processes if process.port]
            usage = Usage(processes)
            await runs.rows("SELECT /* benchmark */ pg_stat_statements_reset()")
            with readers_of(variant, ports) as readers:
                usage.start()
                for ids in all_ids:
                    await activate(runs, ids)
                    await ended(runs, ids, processes)
                used = usage.stop()
            statements = await runs.rows("""
                SELECT /* benchmark */ sum(calls)::int,
                    sum(calls) FILTER (WHERE query IN ('COMMIT', 'ROLLBACK'))::int
                FROM pg_stat_statements JOIN pg_database d ON d.oid = dbid
                WHERE datname = current_database() AND query !~ 'benchmark'
            """)
            scrapes = describe_scrapes(readers, processes)
            memory = {f"{p.role} {number}": p.mib() for number, p in enumerate(processes)}
        finally:
            for process in processes:
                process.process.terminate()
            for process in processes:
                process.process.wait()
        output.seek(0)
        logged = output.read().decode().splitlines()
    ids = [run for batch in all_ids for run in batch]
    whole = steps = 0.0
    for batch in all_ids:  # From the first claim to the last result.
        ((took, done),) = await runs.rows(
            "SELECT extract(epoch FROM max(finished_at) - min(started_at))::float, "
            "count(*) FILTER (WHERE outcome = 'succeeded') "
            "FROM step_attempts WHERE run_id = ANY(:i)",
            i=batch,
        )
        whole += took
        steps += done
    states = await runs.rows("SELECT DISTINCT state FROM runs WHERE id = ANY(:i)", i=ids)
    assert states == [("succeeded",)], states
    ((repeated,),) = await runs.rows("SELECT count(*) FROM step_attempts WHERE attempt > 1")
    ((calls, transactions),) = statements
    times = await runs.rows(
        "SELECT extract(epoch FROM a.finished_at - a.started_at)::float, "
        "extract(epoch FROM a.started_at - s.ready_at)::float "
        "FROM step_attempts a JOIN steps s USING (run_id, node_id) WHERE run_id = ANY(:i)",
        i=ids,
    )
    return {
        "load": cell.load,
        "workers": cell.workers,
        "per_second": steps / whole,
        "seconds": whole,
        "amount": steps,
        "all_steps": steps + warm_amount * warm_size,
        "ms": cuts([step for step, _ in times]),
        "claim_ms": cuts([claim for _, claim in times]),
        "cpu_ms": {name: cpu / steps * 1000 for name, cpu in used.items()},
        "memory_mib": memory,
        "statements": calls / steps,
        "transactions": transactions / steps,
        "repeated": repeated,
        "logged": len(logged),
        "log": logged[:3],
        **scrapes,
    }


class Usage:
    """Processor time and memory of each process and container, between two moments."""

    def __init__(self, processes: list[Process]) -> None:
        self._processes = processes

    def _now(self) -> dict[str, float]:
        """Seconds of a processor. Also of this program, and of everything on this machine."""
        own = os.times()
        everything = scaling.machine()[0] / load.TICKS
        found = {service: scaling.cpu_of(service) for service in ("postgres", "redis")}
        for number, process in enumerate(self._processes):
            found[f"{process.role} {number}"] = process.cpu()
        return found | {"test": own.user + own.system, "machine": everything}

    def start(self) -> None:
        self._before = self._now()

    def stop(self) -> dict[str, float]:
        return {name: now - self._before[name] for name, now in self._now().items()}


# The API


async def measure_api(
    runs: Runs,
    round_number: int,
    variants: list[str],
    requests: list[tuple[str, int, int]],
    write: Callable[..., None],
) -> None:
    """All variants run at the same time, and get the same requests one after the other."""
    await runs.rows("TRUNCATE runs, workers CASCADE")
    workflow_id = await published(runs.api, shape("linear", 10))
    run_id = (await start(runs.api, workflow_id))["id"]
    calls: dict[str, Call] = {
        "GET run": lambda http: http.get(f"/runs/{run_id}"),
        "POST run": lambda http: http.post(
            f"/workflows/{workflow_id}/runs", json={}, headers=key()
        ),
        "GET operations": lambda http: http.get("/operations"),
    }
    servers: dict[str, Process] = {}
    clients: dict[str, httpx.AsyncClient] = {}
    with tempfile.TemporaryFile() as output:
        try:
            for number, variant in enumerate(variants):
                (port,) = ports_for(variant, 1)
                address = FIRST_PORT + 20 + number
                servers[variant] = Process(
                    "api",
                    port and port + number,
                    output,
                    before=variant == "before",
                    API_PORT=str(address),
                )
                clients[variant] = httpx.AsyncClient(
                    base_url=f"http://127.0.0.1:{address}/api/v1", timeout=60, trust_env=False
                )
            for client in clients.values():
                await answers(client)
            for place, (name, at_once, count) in enumerate(requests):
                for variant in in_turn(variants, round_number + place):
                    call, client = calls[name], clients[variant]
                    await send(call, client, 50, at_once)
                    server = servers[variant]
                    before = server.cpu()
                    ports = [server.port] if server.port else []
                    with readers_of(variant, ports) as readers:
                        took, whole = await send(call, client, count, at_once)
                    cpu = server.cpu() - before
                    write(
                        round=round_number,
                        variant=variant,
                        load=name,
                        at_once=at_once,
                        per_second=count / whole,
                        seconds=whole,
                        amount=count,
                        ms=cuts(took),
                        cpu_ms={"api": cpu / count * 1000},
                        memory_mib={"api": server.mib()},
                        **describe_scrapes(readers, [server]),
                    )
        finally:
            for client in clients.values():
                await client.aclose()
            for server in servers.values():
                server.process.terminate()
                server.process.wait()
        output.seek(0)
        assert not output.read(), "The API logged an error"


async def answers(client: httpx.AsyncClient, seconds: float = 30) -> None:
    async with asyncio.timeout(seconds):
        while True:
            try:
                (await client.get("/health")).raise_for_status()
            except httpx.HTTPError:
                await asyncio.sleep(0.1)
            else:
                return


async def send(
    call: Call, client: httpx.AsyncClient, amount: int, at_once: int
) -> tuple[list[float], float]:
    """The duration of each request, and of all together."""
    took = []
    numbers = iter(range(amount))

    async def one_connection() -> None:
        for _ in numbers:  # Shared, so that all of them are busy until the end.
            begun = time.perf_counter()
            (await call(client)).raise_for_status()
            took.append(time.perf_counter() - begun)

    begun = time.perf_counter()
    await asyncio.gather(*(one_connection() for _ in range(at_once)))
    return took, time.perf_counter() - begun


# The endpoint alone


def measure_endpoint(write: Callable[..., None], *, tiny: bool) -> None:
    """How long an answer takes with every combination of labels. Nothing else happens.

    Many of them can't occur, such as each method for each route. The real maximum is in
    docs/architecture/metrics-catalogue.md.
    """
    from flowforge_api.main import API_V1_PREFIX, create_app  # noqa: PLC0415
    from flowforge_shared.metrics import Metrics  # noqa: PLC0415

    routes = [path for path in create_app().openapi()["paths"] if path.startswith(API_V1_PREFIX)]
    roles: tuple[Any, ...] = ("worker", "orchestrator", "api", "all")
    for role in roles:
        metrics = Metrics(role, "0", routes if role == "api" else ())
        for name, metric in metrics.metrics.items():
            labels = metrics.values[name]
            if metric.source == "event":
                for values in itertools.product(*labels.values()):
                    child = metrics.child(name, dict(zip(labels, values, strict=True)))
                    if metric.kind == "histogram":
                        child.observe(0.01)
            elif len(labels) < 2:
                metrics.snapshot[name] = (
                    {value: 1.0 for values in labels.values() for value in values} if labels else 1
                )
        took = []
        for _ in range(20 if tiny else 300):
            begun = time.perf_counter()
            text = metrics.text()
            took.append(time.perf_counter() - begun)
        amount = len(series(text.decode()))
        write(role=role, series=amount, bytes=len(text), ms=cuts(took), amount=len(took))


# The order, the file and the containers


def in_turn(variants: list[str], number: int) -> list[str]:
    first = number % len(variants)
    return variants[first:] + variants[:first]


class Results:
    """A file that only grows. Whatever was measured stays in it."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self.rows = []
        if path.exists():
            for line in path.read_text().splitlines():
                try:
                    self.rows.append(json.loads(line))
                except ValueError:
                    print("Ignored an incomplete line of an interrupted measurement")
            if self.rows and not path.read_text().endswith("\n"):
                with path.open("a") as file:
                    file.write("\n")

    def write(self, **row: Any) -> None:
        row = {"session": SESSION, **row}
        self.rows.append(row)
        with self._path.open("a") as file:
            file.write(json.dumps(row) + "\n")
        if "per_second" in row:
            shown = {
                name: value
                for name in ("round", "load", "workers", "at_once", "variant")
                if (value := row.get(name)) is not None
            }
            print(time.strftime("%H:%M:%S"), *shown.values(), f"{row['per_second']:.1f}/s")
            sys.stdout.flush()

    def rounds(self, variants: list[str], **which: object) -> set[int]:
        """Those in which every variant was measured, without an interruption."""
        found: dict[tuple[str, int], set[str]] = {}
        for row in self.rows:
            if all(row.get(name) == value for name, value in which.items()):
                found.setdefault((row["session"], row["round"]), set()).add(row["variant"])
        return {number for (_, number), seen in found.items() if set(variants) <= seen}


def environment() -> dict[str, Any]:
    def output(*command: str) -> str:
        return subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=False).stdout

    processor = Path("/proc/cpuinfo").read_text().split("model name")[1].split("\n")[0]
    memory = int(Path("/proc/meminfo").read_text().split()[1]) / 1024**2
    return {
        "kind": "environment",
        "commit": output("git", "rev-parse", "--short", "HEAD").strip(),
        "changed_files": len(output("git", "status", "--porcelain").splitlines()),
        "before": os.environ.get("BEFORE"),
        "processor": processor.strip(" :\t"),
        "cores": os.cpu_count(),
        "memory_gib": round(memory, 1),
        "python": sys.version.split()[0],
        "busy_before": os.getloadavg()[0],
        "command": sys.argv[1:],
    }


async def measure_all(runs: Runs, options: argparse.Namespace, results: Results) -> None:
    await runs.rows("CREATE EXTENSION IF NOT EXISTS pg_stat_statements")
    variants: list[str] = options.variants.split(",")
    begun = time.monotonic()

    def is_over() -> bool:
        return bool(options.minutes and time.monotonic() - begun > options.minutes * 60)

    async def engine_round(number: int) -> None:
        port, password = int(os.environ["REDIS_PORT"]), os.environ["REDIS_PASSWORD"]
        async with Redis(port=port, password=password) as redis:
            for cell in CELLS:
                which = {"kind": "engine", "load": cell.load, "workers": cell.workers}
                if (
                    is_over()
                    or number >= (options.rounds or cell.rounds)
                    or (options.workers and options.workers != cell.workers)
                    or not any(part in cell.load for part in options.only.split(","))
                    or number in results.rounds(variants, **which)
                ):
                    continue
                for variant in in_turn(variants, number):
                    row = await measure_engine(runs, redis, cell, variant, tiny=options.tiny)
                    results.write(kind="engine", round=number, variant=variant, **row)

    async def api_round(number: int) -> None:
        chosen = [
            (load, at_once, amount // 50 if options.tiny else amount)
            for load, at_once, amount in REQUESTS
            if any(part in f"{load} with {at_once} at once" for part in options.only.split(","))
        ]
        load, at_once, _ = chosen[-1]
        last = {"kind": "api", "load": load, "at_once": at_once}
        if number < (options.rounds or API_ROUNDS) and number not in results.rounds(
            variants, **last
        ):

            def write(**row: Any) -> None:
                results.write(kind="api", **row)

            await measure_api(runs, number, variants, chosen, write)

    one_round = {"engine": engine_round, "api": api_round}[options.what]
    for number in range(options.rounds or max(cell.rounds for cell in CELLS)):
        if is_over():
            print("The time is over. Start it again to continue.")
            return
        await one_round(number)
    print("The time is over. Start it again to continue." if is_over() else "Nothing is missing.")


def execute(scenario: Callable[[Runs], Awaitable[None]]) -> None:
    """With the API in this process, for preparing. Its queries need no transactions."""

    async def without_transactions(runs: Runs) -> None:
        database = runs.database.execution_options(isolation_level="AUTOCOMMIT")
        await scenario(replace(runs, database=database))

    load.SCENARIOS["monitoring"] = without_transactions
    asyncio.run(load.run(["monitoring"]))


def with_stack(action: Callable[[Stack], None]) -> None:
    """Containers of its own, with a PostgreSQL that counts statements. Removed in any case."""
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    os.environ.update(ENVIRONMENT | {"LOG_LEVEL": "ERROR"})
    os.environ.pop("METRICS_PORT", None)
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
            stack.compose("stop", "api")  # Only its migrations were needed.
            action(stack)
        finally:
            stack.compose("down", "--volumes")


def main() -> None:
    parser = argparse.ArgumentParser(description="What do the metrics cost?")
    parser.add_argument("what", choices=("engine", "api", "endpoint"))
    parser.add_argument("file", type=Path)
    parser.add_argument("--variants", default="off,15")
    parser.add_argument("--only", default="", help="parts of names, as 'POST run with 1 at once'")
    parser.add_argument("--workers", type=int)
    parser.add_argument("--rounds", type=int, help="instead of the number for each load")
    parser.add_argument("--minutes", type=float, help="begin nothing new after this time")
    parser.add_argument("--tiny", action="store_true", help="only shows that the program works")
    options = parser.parse_args()
    results = Results(options.file)
    results.write(**environment())
    if options.what == "endpoint":
        os.environ.update(ENVIRONMENT | {"LOG_LEVEL": "ERROR"})
        measure_endpoint(lambda **row: results.write(kind="endpoint", **row), tiny=options.tiny)
        return

    with_stack(lambda _: execute(lambda runs: measure_all(runs, options, results)))


if __name__ == "__main__":
    main()
