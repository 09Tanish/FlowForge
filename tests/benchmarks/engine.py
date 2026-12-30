"""Measures complete runs: uv run python tests/benchmarks/engine.py [NODES...] [SHAPES...]

With "uncached", every event loads the whole state, as before Phase 1C.2. With "recovery", it
measures what a new engine needs before it continues an interrupted run.

Needs the containers of the integration tests, which it starts and removes. No product code changes:
it counts statements and times transactions from outside. docs/benchmarks/phase-1c-engine.md
explains the results.
"""

import asyncio
import os
import resource
import statistics
import sys
import time
from pathlib import Path
from typing import Any
from uuid import UUID

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "integration"))

from conftest import ENVIRONMENT, Stack  # noqa: E402
from engines import Parts, Runs, node, workflow  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402
from sqlalchemy import event  # noqa: E402

from flowforge_api.config import ApiSettings  # noqa: E402
from flowforge_api.main import create_app  # noqa: E402
from flowforge_engine import main, orchestrator, worker  # noqa: E402
from flowforge_engine.config import EngineSettings  # noqa: E402
from flowforge_engine.storage import Storage  # noqa: E402
from flowforge_shared import runs as saved_runs  # noqa: E402
from flowforge_shared.database import create_engine  # noqa: E402


def shape(kind: str, nodes: int) -> dict[str, Any]:
    """Every shape has exactly this number of nodes, including the start."""
    names = [f"s{i:05}" for i in range(nodes - 1)]
    if kind == "linear":
        pairs = zip(["start", *names], names, strict=False)
        return workflow(*map(node, names), edges=[f"{a} {b}" for a, b in pairs])
    if kind == "fan-out":
        return workflow(*map(node, names), edges=[f"start {name}" for name in names])
    if kind == "wide join":
        *middle, last = names
        edges = [f"start {name}" for name in middle] + [f"{name} {last}" for name in middle]
        return workflow(*map(node, middle), node(last, "merge"), edges=edges)
    # Branching: groups of a condition, two paths and a merge, of which each run takes one path.
    parts, edges, before = [], [], "start"
    for i in range(0, len(names) - 4, 5):
        fields, condition, high, low, join = names[i : i + 5]
        parts += [
            node(fields, "constant", value={"n": i}),
            node(condition, "condition", field="n", operator="greater_than", value=nodes / 2),
            node(high),
            node(low),
            node(join, "merge"),
        ]
        edges += [f"{before} {fields}", f"{fields} {condition}", f"{condition}:true {high}"]
        edges += [f"{condition}:false {low}", f"{high} {join}", f"{low} {join}"]
        before = join
    return workflow(*parts, edges=edges)


class Meter:
    """Watches the engine that runs in this process."""

    def __init__(self) -> None:
        self.statements = 0
        self.transactions: list[float] = []
        self.claims: list[float] = []
        self.loads: list[float] = []
        self.complete_loads = 0
        load, claim = worker.load_locked_run, worker.Worker.claim
        load_completely = saved_runs.load_execution
        transaction = Storage.transaction

        async def timed_load(*args: Any) -> Any:
            started = time.perf_counter()
            result = await load(*args)
            self.loads.append(time.perf_counter() - started)
            return result

        async def counted_load(*args: Any) -> Any:
            self.complete_loads += 1
            return await load_completely(*args)

        async def timed_claim(this: worker.Worker, message: Any) -> Any:
            started = time.perf_counter()
            result = await claim(this, message)
            if result:
                self.claims.append(time.perf_counter() - started)
            return result

        meter = self

        class Timed:
            def __init__(self, inner: Any) -> None:
                self.inner = inner

            async def __aenter__(self) -> Any:
                self.started = time.perf_counter()
                return await self.inner.__aenter__()

            async def __aexit__(self, *error: object) -> Any:
                result = await self.inner.__aexit__(*error)
                meter.transactions.append(time.perf_counter() - self.started)
                return result

        for module in (saved_runs, worker, orchestrator):
            vars(module)["load_locked_run"] = timed_load
        vars(saved_runs)["load_execution"] = counted_load
        worker.Worker.claim = timed_claim  # type: ignore[method-assign]
        Storage.transaction = lambda this, *names: Timed(transaction(this, *names))  # type: ignore[method-assign,assignment,return-value]

    def watch(self, engine: Any) -> None:
        def count(*_: object) -> None:
            self.statements += 1

        event.listen(engine.sync_engine, "before_cursor_execute", count)

    def reset(self) -> None:
        self.statements = self.complete_loads = 0
        for values in (self.transactions, self.claims, self.loads):
            values.clear()


def ms(values: list[float], *, high: bool = False) -> str:
    if not values:
        return "-"
    value = statistics.quantiles(values, n=20)[18] if high else statistics.median(values)
    return f"{value * 1000:.1f}"


async def measure(
    runs: Runs, settings: EngineSettings, meter: Meter, kind: str, nodes: int
) -> None:
    run_id = await runs.submit(shape(kind, nodes))
    meter.reset()
    cpu = time.process_time()
    stopping = asyncio.Event()
    started = time.perf_counter()
    engine = asyncio.create_task(main.run_engine(settings, stopping))
    await runs.wait(lambda: runs.has_ended(run_id), seconds=3600)
    ((seconds,),) = await runs.rows(
        "SELECT extract(epoch FROM finished_at - started_at)::float FROM runs WHERE id = :id",
        id=UUID(run_id),
    )
    cpu = time.process_time() - cpu
    stopping.set()
    await engine
    assert (await runs.read(run_id))["state"] == "succeeded"
    ((executed,),) = await runs.rows(
        "SELECT count(*) FROM step_attempts WHERE run_id = :id", id=UUID(run_id)
    )
    memory = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    print(
        f"| {kind} | {nodes:,} | {executed:,} | {seconds:.2f} | {seconds / executed * 1000:.1f} | "
        f"{meter.statements / executed:.1f} | {ms(meter.transactions)} / "
        f"{ms(meter.transactions, high=True)} | {ms(meter.claims)} / "
        f"{ms(meter.claims, high=True)} | "
        f"{ms(meter.loads)} | {meter.complete_loads / executed * 100:.1f} % | "
        f"{cpu / (time.perf_counter() - started) * 100:.0f} % | {memory:.0f} |",
        flush=True,
    )


async def measure_recovery(runs: Runs, settings: EngineSettings, nodes: int) -> None:
    run_id = await runs.submit(shape("linear", nodes))
    stopping = asyncio.Event()
    engine = asyncio.create_task(main.run_engine(settings, stopping))
    await runs.wait_for_step(run_id, "s00002", "succeeded")
    stopping.set()
    await engine
    fresh = Parts(runs.database, settings)
    started = time.perf_counter()
    while await fresh.orchestrator.check_next_run():
        pass
    checked = time.perf_counter() - started
    await fresh.claim()
    claimed = time.perf_counter() - started
    print(f"| {nodes:,} | {checked * 1000:.0f} | {claimed * 1000:.0f} |", flush=True)
    assert (await runs.api.post(f"/runs/{run_id}/cancel")).status_code == 200


async def run(sizes: list[int], kinds: list[str]) -> None:
    api_settings = ApiSettings()
    app = create_app(api_settings)
    meter = Meter()

    def watched(settings: Any, name: str) -> Any:
        engine = create_engine(settings, name)
        meter.watch(engine)
        return engine

    vars(main)["create_engine"] = watched
    async with (
        app.router.lifespan_context(app),
        AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test/api/v1", timeout=60
        ) as http,
    ):
        runs = Runs(http, app.state.engine)
        if kinds == ["recovery"]:
            print("| Nodes | Run checked, ms | Next step claimed, ms |\n| --- | --- | --- |")
            for nodes in sizes:
                await measure_recovery(runs, EngineSettings(), nodes)
            return
        print(
            "| Shape | Nodes | Executed | Total s | ms per step | Statements per step | "
            "Transaction ms, median / p95 | Claim ms, median / p95 | State ms | "
            "Loaded completely | CPU | Memory MiB |"
        )
        print("|" + " --- |" * 12)
        for nodes in sizes:
            for kind in kinds:
                await measure(runs, EngineSettings(), meter, kind, nodes)


if __name__ == "__main__":
    numbers = [int(a) for a in sys.argv[1:] if a.isdigit()] or [10, 100, 1000]
    names = [a for a in sys.argv[1:] if not a.isdigit()]
    if "uncached" in names:
        names.remove("uncached")
        Storage.keep = lambda *_: None  # type: ignore[method-assign]
    os.environ.update(ENVIRONMENT)
    stack = Stack()
    stack.compose("down", "--volumes")
    try:
        stack.compose("up", "--build", "--wait", "api")
        asyncio.run(run(numbers, names or ["linear", "branching", "fan-out", "wide join"]))
    finally:
        stack.compose("down", "--volumes")
