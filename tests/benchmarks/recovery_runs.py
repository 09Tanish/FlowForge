"""Measures recovery runs: how long creating one takes, what it saves, and what executing it costs.

    uv run python tests/benchmarks/recovery_runs.py [SCENARIOS...]

Scenarios: sizes, outputs, chains, together, history, throughput. Every request goes through the
API. One step of each kind was executed by the engine, and all others are copies of these, with
every row. docs/benchmarks/phase-2c4.md explains the results.
"""

import asyncio
import contextlib
import os
import secrets
import sys
import tempfile
import time
import tracemalloc
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from uuid import UUID

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "tests" / "integration"), str(ROOT / "tests" / "benchmarks")]

import engines  # noqa: E402
import load  # noqa: E402
from conftest import ENVIRONMENT, Stack  # noqa: E402
from engines import Parts, Runs, chain, copy_run, node, workflow  # noqa: E402
from failed_runs import asking, fill, measure  # noqa: E402
from nodes import call  # noqa: E402
from retries import KNOWN, Processes, Transactions, empty, parts_of_engine, shown, tidy  # noqa: E402
from sqlalchemy import Engine, event  # noqa: E402

import flowforge_api.runs as api_runs  # noqa: E402
import flowforge_api.workflows as api_workflows  # noqa: E402
from flowforge_engine import storage  # noqa: E402

SIZES = (10, 100, 1_000, 10_000)
FAILED = "SELECT id::text FROM runs WHERE state = 'failed'"
TABLES = ("runs", "steps", "step_outputs", "step_attempts", "run_events")


async def failed(runs: Runs, steps: int, size: int = 1) -> str:
    """A run in which half of the steps have succeeded, and one has failed.

    All of them get the input of the run, and give it back. The rest was never executed.
    """
    names = [f"s{number:05}" for number in range(steps - 2)]
    body = workflow(
        *(node(name) for name in names),
        call("bad", "authentication_failed"),
        edges=["start bad", *(f"start {name}" for name in names)],
    )
    run_id = await runs.submit(body, {"data": secrets.token_hex(size // 2)})
    async with parts_of_engine() as parts:
        await parts.orchestrator.start_next_run()
        await parts.complete("start")
        claims = [await parts.claim() for _ in range(2)]
        assert {claim.node for claim in claims} == {"bad", names[0]}
        for claim in sorted(claims, key=lambda claim: claim.node, reverse=True):
            await parts.worker._handle(claim)
    done = names[1 : steps // 2]
    update = "UPDATE steps SET state = 'succeeded', attempt = 1 WHERE run_id = :id "
    await runs.rows(f"{update} AND node_id = ANY(:done)", id=UUID(run_id), done=done)
    for table in ("step_attempts", "step_outputs"):
        await runs.rows(
            f"INSERT INTO {table} SELECT copy.* FROM {table} one, unnest(cast(:done AS text[])) "  # noqa: S608
            "name, LATERAL jsonb_populate_record(one, jsonb_build_object('node_id', name)) copy "
            "WHERE one.run_id = :id AND one.node_id = :first",
            id=UUID(run_id), done=done, first=names[0],
        )  # fmt: skip
    return run_id


async def recover(runs: Runs, run_id: str) -> str:
    response = await runs.api.post(f"/runs/{run_id}/recovery", json={"confirm": []})
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


async def bytes_of(runs: Runs) -> dict[str, int]:
    return {
        name: (await runs.rows(f"SELECT pg_total_relation_size('{name}')"))[0][0] for name in TABLES
    }


def grown(before: dict[str, int], after: dict[str, int], number: int) -> str:
    return ", ".join(f"{t} {(after[t] - before[t]) / number / 1024:,.1f} KiB" for t in TABLES)


@asynccontextmanager
async def counting() -> AsyncIterator[list[str]]:
    """Every statement of this process."""
    seen: list[str] = []

    def note(_: Any, __: Any, statement: str, *___: Any) -> None:
        seen.append(statement)

    event.listen(Engine, "before_cursor_execute", note)
    try:
        yield seen
    finally:
        event.remove(Engine, "before_cursor_execute", note)


async def took(action: Callable[[], Awaitable[Any]]) -> float:
    begun = time.perf_counter()
    await action()
    return (time.perf_counter() - begun) * 1000


async def creating(runs: Runs, run_id: str, number: int, watch: Transactions) -> None:
    """Continue this many copies of a run, one after another. The first ones only warm up."""
    await copy_run(runs, run_id, number + 3)
    await tidy(runs)
    first, *others = [name for (name,) in await runs.rows(FAILED)]
    for other in others[:3]:
        await recover(runs, other)
    async with counting() as seen:
        previews = [await took(asking(runs, f"/runs/{one}/recovery")) for one in others[3:]]
        looked = len(seen) / len(previews)
        before = await bytes_of(runs)
        seen.clear()
        watch.clear()
        ms = [await took(lambda one=one: recover(runs, one)) for one in others[3:]]  # type: ignore[misc]
        asked, transactions = len(seen) / number, watch.ms["other"][:number]
        after = await bytes_of(runs)
    again = [await took(lambda: runs.api.post(f"/runs/{others[3]}/recovery", json={}))
             for _ in range(20)]  # fmt: skip
    tracemalloc.start()
    await recover(runs, first)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    print(f"  creating it: {shown(ms)} ms, {number} times, {asked:.0f} statements")
    print(f"  its transaction: {shown(transactions)} ms")
    print(f"  the preview: {shown(previews)} ms, {looked:.0f} statements")
    print(f"  asking once more: {shown(again)} ms")
    print(f"  most memory at once: {peak / 1e6:.1f} MB")
    print(f"  saved for each: {grown(before, after, number)}", flush=True)


async def sizes(runs: Runs) -> None:
    watch = Transactions()
    for steps in SIZES:
        await empty(runs)
        print(f"sizes: a run with {steps:,} steps")
        await creating(runs, await failed(runs, steps), 20 if steps > 1_000 else 60, watch)


async def outputs(runs: Runs) -> None:
    watch = Transactions()
    for size in (1, 250_000, 1_000_000):
        await empty(runs)
        print(f"outputs: a run with 40 steps, results and an input of {size:,} bytes each")
        await creating(runs, await failed(runs, 40, size), 10, watch)
        async with parts_of_engine() as parts:
            begun = time.perf_counter()
            assert await parts.orchestrator.start_next_run()
            claim = await parts.claim()
            await parts.worker._handle(claim)
            ms = (time.perf_counter() - begun) * 1000
        print(f"  starting it and executing its first step: {ms:.0f} ms", flush=True)


async def chains(runs: Runs) -> None:
    """Each run of the chain is cancelled at once. Or it executes one more step before that."""
    depth, longest = 1, 1_000
    first = last = await failed(runs, 100)
    ms = []
    while depth <= longest:
        begun = time.perf_counter()
        new = await recover(runs, last)
        ms.append((time.perf_counter() - begun) * 1000)
        assert (await runs.api.post(f"/runs/{new}/cancel")).status_code == 200
        last, depth = new, depth + 1
        if depth in (11, 101, 1_001):
            await tidy(runs)
            print(f"chains: {depth:,} runs of 100 steps that continue each other")
            print(f"  the last {min(depth - 1, 50)} new ones: {shown(ms[-50:])} ms")
            for name, one in (("first", first), ("last", last)):
                ask = asking(runs, "/runs", chain_of=one, limit=20)
                await measure(f"  a page of the chain, asked for the {name}", ask, None)
            await measure("  the last run", asking(runs, f"/runs/{last}"), None)
            await measure("  its steps", asking(runs, f"/runs/{last}/steps", limit=100), 100)
    await empty(runs)
    last = await runs.submit(chain(300))
    async with parts_of_engine() as parts:
        ms, starts = [], []
        for number in range(300):
            begun = time.perf_counter()
            await parts.orchestrator.start_next_run()
            await one_step(parts)
            starts.append((time.perf_counter() - begun) * 1000)
            assert (await runs.api.post(f"/runs/{last}/cancel")).status_code == 200
            if number < 299:
                begun = time.perf_counter()
                last = await recover(runs, last)
                ms.append((time.perf_counter() - begun) * 1000)
    sources = "SELECT count(DISTINCT reused_from_run_id) FROM steps WHERE run_id = :id"
    ((found,),) = await runs.rows(sources, id=UUID(last))
    print(f"chains: 300 runs with one more result in each. The last has {found} sources")
    for name, values in (("creating", ms), ("starting it, with one step", starts)):
        print(
            f"  {name}, the first 50: {shown(values[:50])} ms, the last 50: {shown(values[-50:])}"
        )


async def one_step(parts: Parts) -> None:
    await parts.worker._handle(await parts.claim())


async def together(runs: Runs) -> None:
    """Many requests at once. The API has as many connections as in production."""
    conflicts = "SELECT deadlocks FROM pg_stat_database WHERE datname = current_database()"
    for steps in (10, 1_000):
        await empty(runs)
        run_id = await failed(runs, steps)
        await copy_run(runs, run_id, 200)
        await tidy(runs)
        ids = [one for (one,) in await runs.rows(FAILED)]
        await recover(runs, ids.pop())
        before = await runs.rows(conflicts)
        for name, targets in {
            "for the same run": [ids[0]] * 100,
            "for 100 runs of one workflow": ids[1:101],
        }.items():
            waiting: list[int] = []
            watcher = asyncio.create_task(watch_locks(runs, waiting))
            statuses: list[int] = []

            async def one(target: str) -> float:
                begun = time.perf_counter()
                path = f"/runs/{target}/recovery"
                statuses.append((await runs.api.post(path, json={})).status_code)  # noqa: B023
                return (time.perf_counter() - begun) * 1000

            begun = time.perf_counter()
            ms = await asyncio.gather(*(one(target) for target in targets))
            whole = time.perf_counter() - begun
            watcher.cancel()
            assert statuses.count(201) == len(set(targets))
            assert statuses.count(201) + statuses.count(200) == 100
            print(
                f"together: 100 requests {name}, {steps:,} steps: {whole:.2f} s in all, "
                f"{shown(ms)} ms, at most {max(waiting, default=0)} wait for a lock"
            )
        assert await runs.rows(conflicts) == before
        query = "SELECT count(*), count(DISTINCT recovers_run_id) FROM runs WHERE origin_run_id"
        assert await runs.rows(f"{query} IS NOT NULL") == [(102, 102)]


async def watch_locks(runs: Runs, seen: list[int]) -> None:
    async with runs.database.connect() as connection:
        while True:
            found = await connection.exec_driver_sql(engines.QUEUE)
            seen.append(found.scalar_one())
            await connection.rollback()
            await asyncio.sleep(0.005)


async def history(runs: Runs) -> None:
    """100,000 failures, of which some were continued, with as many successful runs beside them."""
    await fill(runs)
    done = 0
    for number in (20, 50_000):
        # Those are the oldest ones, so that the filter has to look for them.
        await runs.rows(
            "INSERT INTO runs (id, workflow_id, workflow_version, state, input, recovers_run_id, "
            "origin_run_id, started_at, finished_at) SELECT gen_random_uuid(), workflow_id, "
            "workflow_version, 'succeeded', input, id, id, now(), now() FROM (SELECT * FROM runs "
            "WHERE state = 'failed' ORDER BY finished_at OFFSET :done LIMIT :number) old",
            done=done, number=number - done,
        )  # fmt: skip
        done = number
        await tidy(runs)
        print(f"history: 100,000 failures, {number:,} of them continued")
        for query in ({}, {"recovered": "true"}, {"recovered": "false"}):
            found = min(50, number) if query == {"recovered": "true"} else 50
            await measure(f"  first page {query}", asking(runs, "/failures", **query), found)
        rare = {"recovered": "true", "code": "rate_limited"}
        await measure(f"  first page {rare}", asking(runs, "/failures", **rare), None)
        query = "SELECT recovers_run_id::text FROM runs WHERE recovers_run_id IS NOT NULL LIMIT 1"
        ((old,),) = await runs.rows(query)
        await measure("  its chain", asking(runs, "/runs", chain_of=old), 2)
        await measure("  one failure", asking(runs, f"/failures/{old}"), None)
        await measure("  first page of all runs", asking(runs, "/runs"), 50)
    query = (
        "SELECT f.id::text FROM runs f JOIN step_attempts a ON a.run_id = f.id WHERE "
        "f.state = 'failed' AND a.final_reason = 'not_in_policy' AND NOT EXISTS "
        "(SELECT 1 FROM runs r WHERE r.recovers_run_id = f.id) LIMIT 105"
    )
    ids = [one for (one,) in await runs.rows(query)]
    ms = [await took(lambda one=one: recover(runs, one)) for one in ids]  # type: ignore[misc]
    print(f"history: continuing one of them: {shown(ms[5:])} ms", flush=True)


async def throughput(runs: Runs) -> None:
    """Executing 200 runs with 20 steps each: new ones, and ones that take over 200 more."""
    for name, reused in {"new runs": 0, "recovery runs": 200, "new runs again": 0}.items():
        await empty(runs)
        body = chain(reused + 20)
        if reused:
            body["nodes"].append(call("bad", "authentication_failed"))
            body["edges"].append({"id": "last", "source": f"s{reused - 1:05}", "target": "bad"})
        run_id = await runs.submit(body)
        if reused:
            async with parts_of_engine() as parts:
                while not await runs.has_ended(run_id):
                    await parts.orchestrator.work()
                    while claim := await parts.next_claim():
                        await parts.worker._handle(claim)
            await copy_run(runs, run_id, 199)
            for (one,) in await runs.rows(FAILED):
                await recover(runs, one)
        else:
            await copy_run(runs, run_id, 199)
        await tidy(runs)
        processes = Processes(2)  # There, "bad" succeeds.
        busy = "SELECT count(*) FROM runs WHERE finished_at IS NULL"
        while await runs.rows(busy) != [(0,)]:  # noqa: ASYNC110
            await asyncio.sleep(0.5)
        await processes.stop()
        query = (
            "SELECT count(*), extract(epoch FROM max(a.finished_at) - min(a.started_at))::float "
            "FROM step_attempts a JOIN runs r ON r.id = a.run_id WHERE r.state = 'succeeded'"
        )
        ((steps, seconds),) = await runs.rows(query)
        print(f"throughput: {name}: {steps:,} steps, {steps / seconds:.0f} in a second", flush=True)


SCENARIOS = {f.__name__: f for f in (sizes, outputs, chains, together, history, throughput)}

if __name__ == "__main__":
    for module in (engines, api_runs, api_workflows, storage):
        vars(module)["BUILTIN_TYPES"] = KNOWN
    os.environ.update(
        ENVIRONMENT
        | {"API_RETRIES_ENABLED": "true", "LOG_LEVEL": "ERROR"}
        | {"OUTSIDE_FILE": f"{tempfile.mkdtemp()}/outside"}
    )
    load.SCENARIOS |= SCENARIOS
    stack = Stack()
    stack.compose("down", "--volumes")
    try:
        stack.compose("up", "--build", "--wait", "api")
        stack.compose("stop", "api")  # Only its migrations were needed.
        with contextlib.suppress(KeyboardInterrupt):
            asyncio.run(load.run(sys.argv[1:] or list(SCENARIOS)))
    finally:
        stack.compose("down", "--volumes")
