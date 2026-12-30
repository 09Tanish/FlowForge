"""Measures large results and definitions: uv run python tests/benchmarks/large.py [FILE.jsonl]

Results: chains and fan-outs of 20 steps that pass 10 KB, 100 KB and 1 MB on, with 4 workers, while
a small run is started every quarter of a second. Definitions: how long saving, checking and
publishing take, and how long another request waits. docs/benchmarks/phase-2d3.md has the numbers.
"""

import asyncio
import json
import os
import statistics
import sys
import time
from pathlib import Path
from typing import Any
from uuid import UUID

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "tests" / "integration"), str(ROOT / "tests" / "benchmarks")]

import load  # noqa: E402
from conftest import ENVIRONMENT, Stack  # noqa: E402
from engines import Runs, chain, fan_out  # noqa: E402
from helpers import create, published, start  # noqa: E402
from httpx import AsyncClient  # noqa: E402

FILE = Path(sys.argv[1]) if len(sys.argv) > 1 else None
WORKERS = 4


def report(**row: Any) -> None:
    print(json.dumps(row), flush=True)
    if FILE:
        with FILE.open("a") as file:
            file.write(json.dumps(row) + "\n")


def cuts(values: list[float]) -> dict[str, float]:
    parts = statistics.quantiles(values, n=100, method="inclusive")
    return {f"p{i}_ms": round(parts[i - 1] * 1000, 1) for i in (50, 95, 99)}


async def results(runs: Runs) -> None:
    small = await published(runs.api, chain(3))
    shapes = {"chain": await published(runs.api, chain(20))}
    shapes["fan-out"] = await published(runs.api, fan_out(20))
    orchestrator = load.Engine(await load.spawn(engine_role="orchestrator"))
    workers = [load.Engine(await load.spawn(engine_role="worker")) for _ in range(WORKERS)]
    try:
        for size, amount in ((10, 40), (10_000, 40), (100_000, 20), (1_000_000, 6)):
            for shape, workflow_id in shapes.items():
                text = "x" * size
                began = time.monotonic()
                ids = [
                    (await start(runs.api, workflow_id, input={"text": text}))["id"]
                    for _ in range(amount)
                ]
                beside: list[str] = []
                working = asyncio.create_task(load.ended(runs, ids))
                while not working.done() or len(beside) < 20:
                    beside.append((await start(runs.api, small, input={}))["id"])
                    await asyncio.sleep(0.25)
                await load.ended(runs, beside)
                lasted = await longest(runs, ids)
                report(
                    kind="results",
                    shape=shape,
                    bytes=size,
                    runs=amount,
                    steps_per_second=round(amount * 21 / lasted, 1),
                    megabytes_per_second=round(amount * 21 * size / lasted / 1e6, 1),
                    step=cuts(await load.step_times(runs, ids)),
                    small_run=cuts(await load.durations(runs, beside)),
                    worker_peak_mib=max(worker.memory() for worker in workers),
                    seconds=round(time.monotonic() - began, 1),
                )
    finally:
        for engine in (*workers, orchestrator):
            engine.process.terminate()
            await engine.process.wait()


async def longest(runs: Runs, ids: list[str]) -> float:
    query = (
        "SELECT extract(epoch FROM max(finished_at) - min(created_at)) FROM runs WHERE id = ANY(:i)"
    )
    ((seconds,),) = await runs.rows(query, i=[UUID(one) for one in ids])
    return float(seconds)


async def definitions(runs: Runs) -> None:
    """The API works in this process, so a request that occupies it holds up the others."""
    for nodes in (100, 1_000, 10_000):
        body = chain(nodes - 1)
        times: dict[str, list[float]] = {"save": [], "validate": [], "publish": []}
        delays: list[float] = []
        ending = asyncio.Event()
        watching = asyncio.create_task(watch(runs.api, delays, ending))
        for _ in range(5):
            began = time.monotonic()
            workflow = await create(runs.api, body)
            times["save"].append(time.monotonic() - began)
            path = f"/workflows/{workflow['id']}"
            for action in ("validate", "publish"):
                began = time.monotonic()
                match = {"If-Match": '"1"'}
                answer = await runs.api.post(f"{path}/{action}", headers=match)
                assert answer.is_success, answer.text
                times[action].append(time.monotonic() - began)
        ending.set()
        await watching
        report(
            kind="definitions",
            nodes=nodes,
            kilobytes=round(len(json.dumps(body)) / 1000),
            **{f"{name}_ms": round(statistics.median(v) * 1000, 1) for name, v in times.items()},
            other_request=cuts(delays),
            other_request_longest_ms=round(max(delays) * 1000, 1),
        )


async def watch(api: AsyncClient, delays: list[float], ending: asyncio.Event) -> None:
    while not ending.is_set():
        began = time.monotonic()
        assert (await api.get("/health")).is_success
        delays.append(time.monotonic() - began)
        await asyncio.sleep(0.005)


async def both(runs: Runs) -> None:
    await definitions(runs)
    await results(runs)


if __name__ == "__main__":
    os.environ.update(ENVIRONMENT | {"LOG_LEVEL": "ERROR"})
    stack = Stack()
    stack.compose("down", "--volumes")
    try:
        stack.compose("up", "--build", "--wait", "api")
        stack.compose("stop", "api")  # Only its migrations were needed.
        load.SCENARIOS["large-both"] = both
        asyncio.run(load.run(["large-both"]))
    finally:
        stack.compose("down", "--volumes")
