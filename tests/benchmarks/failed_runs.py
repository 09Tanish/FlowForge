"""Measures the list of failures with 200,000 runs, of which 100,000 have failed.

    uv run python tests/benchmarks/failed_runs.py [SCENARIOS...]

Scenarios: listing, steps, definitions, writing. Every request goes through the API, and every kind
of run was executed once with the nodes of nodes.py. All others are copies of these, with every row.
docs/benchmarks/phase-2c3.md explains the results.
"""

import asyncio
import contextlib
import os
import sys
import tempfile
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "tests" / "integration"), str(ROOT / "tests" / "benchmarks")]

import engines  # noqa: E402
import load  # noqa: E402
from conftest import ENVIRONMENT, Stack  # noqa: E402
from engines import Parts, Runs, chain, copy_run, play, workflow  # noqa: E402
from nodes import call  # noqa: E402
from retries import KNOWN, empty, parts_of_engine, shown, tidy, times  # noqa: E402

import flowforge_api.runs as api_runs  # noqa: E402
import flowforge_api.workflows as api_workflows  # noqa: E402
from flowforge_engine import storage  # noqa: E402

RETRIED: dict[str, Any] = {"max_retries": 1}


async def ended(runs: Runs, parts: Parts, *starts: str, **options: Any) -> str:
    """Execute a run whose step "send" does what is said, after three others."""
    names = [f"s{number:05}" for number in range(3)]
    body = chain(len(names))
    body["nodes"].append(call("send", *starts, **options))
    edge = {"id": "last", "source": names[-1], "target": "send"}
    body["edges"].append(edge)
    if options:
        body["schema_version"] = 2
    run_id = await runs.submit(body)
    await play(runs, parts, run_id)
    return run_id


async def examples(runs: Runs, parts: Parts) -> dict[str, tuple[str, int]]:
    """One run of each kind, and how many there will be."""
    late = await runs.submit(
        workflow(call("send"), edges=["start send"], limits={"deadline_seconds": 60})
    )
    await parts.orchestrator.start_next_run()
    await runs.rows("UPDATE runs SET deadline_at = now() WHERE deadline_at IS NOT NULL")
    assert await parts.orchestrator.expire_next_run()
    busy = "service_failed"
    return {
        "succeeded": (await ended(runs, parts), 100_000),
        "frequent": (await ended(runs, parts, busy), 60_000),
        "retried": (await ended(runs, parts, busy, busy, **RETRIED), 30_000),
        "refused": (await ended(runs, parts, "authentication_failed"), 9_940),
        "rare": (await ended(runs, parts, "rate_limited", "rate_limited", **RETRIED), 20),
        "unknown": (await ended(runs, parts, busy, kind="charge", **RETRIED), 20),
        "late": (late, 20),
    }


async def fill(runs: Runs) -> dict[str, str]:
    """Return the workflow of each kind."""
    async with parts_of_engine() as parts:
        kinds = await examples(runs, parts)
    batches = [
        (run_id, min(5_000, number - begin))
        for run_id, number in kinds.values()
        for begin in range(1, number, 5_000)
    ]

    async def copy() -> None:
        while batches:
            await copy_run(runs, *batches.pop())

    await asyncio.gather(*(copy() for _ in range(4)))
    # Copies ended at the same moment, and real runs don't. Half of the failures were reviewed.
    await runs.rows("UPDATE runs SET finished_at = finished_at - interval '90 days' * random()")
    await runs.rows(
        "INSERT INTO run_reviews SELECT id, CASE WHEN place <= 20 THEN 'investigating' "
        "ELSE 'resolved' END, 'Asked the provider.' FROM (SELECT id, row_number() OVER "
        "(ORDER BY random()) AS place FROM runs WHERE state = 'failed') r WHERE place <= 50000"
    )
    await tidy(runs)
    await vacuum(runs)
    states = "SELECT state, count(*) FROM runs GROUP BY 1 ORDER BY 1"
    assert await runs.rows(states) == [("failed", 100_000), ("succeeded", 100_000)]
    return {name: (await runs.read(run_id))["workflow_id"] for name, (run_id, _) in kinds.items()}


async def vacuum(runs: Runs) -> None:
    database = runs.database.execution_options(isolation_level="AUTOCOMMIT")
    async with database.connect() as connection:
        await connection.exec_driver_sql("VACUUM ANALYZE run_reviews")


def asking(runs: Runs, path: str, **query: Any) -> Callable[[], Awaitable[Any]]:
    async def ask() -> Any:
        response = await runs.api.get(path, params=query)
        assert response.status_code == 200, response.text
        return response.json()

    return ask


async def measure(name: str, ask: Callable[[], Awaitable[Any]], expected: int | None) -> None:
    if expected is not None:
        found = len((await ask())["items"])
        assert found == expected, (name, found)
    begun = time.perf_counter()
    await ask()
    # A slow request is repeated less often, so that everything together stays short.
    number = 300 if time.perf_counter() - begun < 0.05 else 30
    print(f"{name}: {await times(ask, number)}, {number} times", flush=True)


async def listing(runs: Runs) -> None:
    await measure("no failures", asking(runs, "/failures"), 0)
    of = await fill(runs)
    await measure("first page", asking(runs, "/failures"), 50)
    await measure("first page of 20, as in the interface", asking(runs, "/failures", limit=20), 20)
    await measure("first page of 100", asking(runs, "/failures", limit=100), 100)
    page = await asking(runs, "/failures", limit=100)()
    begun, number, seen = time.perf_counter(), 1, {f["run_id"] for f in page["items"]}
    while page["next_cursor"]:
        page = await asking(runs, "/failures", limit=100, cursor=cursor_of(page))()
        seen |= {failure["run_id"] for failure in page["items"]}
        number += 1
        if number == 990:
            far = cursor_of(page)
    took = time.perf_counter() - begun
    assert len(seen) == 100_000
    print(f"all {number:,} pages of 100, one after another: {took:.1f} s", flush=True)
    await measure("the 1,981st page", asking(runs, "/failures", cursor=far), 50)
    for expected, query in [
        (50, {"review": "open"}),
        (50, {"review": "resolved"}),
        (20, {"review": "investigating"}),
        (0, {"review": "ignored"}),
        (50, {"code": "service_failed"}),
        (20, {"code": "rate_limited"}),
        (0, {"code": "timeout"}),
        (50, {"reason": "not_in_policy"}),
        (20, {"reason": "outcome_unknown"}),
        (0, {"reason": "time_exhausted"}),
        (20, {"reason": "deadline_exceeded"}),
        (50, {"workflow_id": of["frequent"]}),
        (20, {"workflow_id": of["rare"]}),
        (0, {"workflow_id": of["succeeded"]}),
        (0, {"workflow_id": str(uuid4())}),
        (50, {"review": "open", "reason": "retries_exhausted", "code": "service_failed"}),
        (0, {"review": "open", "reason": "not_in_policy", "code": "authentication_failed"}),
    ]:
        names = ", ".join(f"{k}={'…' if k == 'workflow_id' else v}" for k, v in query.items())
        await measure(f"{names} ({expected} found)", asking(runs, "/failures", **query), expected)
    run_id = page["items"][0]["run_id"]
    await measure("one failure", asking(runs, f"/failures/{run_id}"), None)
    number = 0

    async def review() -> None:
        nonlocal number
        number += 1
        body = {"status": "investigating", "note": f"The answer number {number}. " * 50}
        response = await runs.api.put(f"/failures/{run_id}/review", json=body)
        assert response.status_code == 200

    await measure("saving a review", review, None)
    size = """
        SELECT relname, pg_size_pretty(pg_relation_size(oid)) FROM pg_class
        WHERE relname IN ('ix_runs_failed', 'ix_step_attempts_failed',
            'ix_step_attempts_failed_code', 'run_reviews', 'pk_run_reviews', 'step_attempts')
        ORDER BY 1
    """
    print(f"sizes: {await runs.rows(size)}", flush=True)


def cursor_of(page: dict[str, Any]) -> str:
    return str(page["next_cursor"])


async def steps(runs: Runs) -> None:
    """All attempts of a step, and runs in which many steps failed."""
    async with parts_of_engine() as parts:
        run_id = await ended(runs, parts, "service_failed", "service_failed", **RETRIED)
    path = f"/runs/{run_id}/steps/send/attempts"
    for number in (13, 1_000):
        await runs.rows(
            "INSERT INTO step_attempts SELECT copy.* FROM step_attempts one, "
            "generate_series(3, :number) n, LATERAL jsonb_populate_record(one, "
            "jsonb_build_object('attempt', n)) copy WHERE one.node_id = 'send' "
            "AND one.attempt = 1 ON CONFLICT DO NOTHING",
            number=number,
        )
        await tidy(runs)
        await measure(f"attempts of a step with {number:,}", asking(runs, path), min(number, 50))
    await empty(runs)
    names = [f"s{number:05}" for number in range(100)]
    async with parts_of_engine() as parts:
        body = workflow(
            *(call(name, "service_failed") for name in names),
            edges=[f"start {name}" for name in names],
        )
        run_id = await runs.submit(body)
        await parts.orchestrator.start_next_run()
        await parts.complete("start")
        for claim in [await parts.claim() for _ in names]:
            await parts.worker._handle(claim)
    await copy_run(runs, run_id, 999)
    await tidy(runs)
    page = await asking(runs, "/failures")()
    assert {failure["failed_step_count"] for failure in page["items"]} == {100}
    await measure("a page of 50 runs with 100 failed steps", asking(runs, "/failures"), 50)


async def definitions(runs: Runs) -> None:
    """The names of the steps are in the workflow, which can be very large."""
    async with parts_of_engine() as parts:
        body = chain(9_998)
        body["nodes"].append(call("send", "service_failed"))
        body["edges"].append({"id": "last", "source": "start", "target": "send"})
        run_id = await runs.submit(body)
        # Only the failed step is executed. The others would need minutes, and change nothing here.
        await parts.orchestrator.start_next_run()
        await parts.complete("start")
        claims = [await parts.claim() for _ in range(2)]
        for claim in claims:
            await parts.worker._handle(claim)
    assert (await runs.read(run_id))["state"] == "failed"
    ((size,),) = await runs.rows("SELECT octet_length(definition::text) FROM workflow_versions")
    await copy_run(runs, run_id, 49)
    await tidy(runs)
    same = asking(runs, "/failures")
    await measure(f"50 runs of one workflow of 10,000 steps ({size / 1e6:.1f} MB)", same, 50)
    # Every other run gets a workflow of its own, with the ID of the run.
    for query in (
        "INSERT INTO workflows (id, draft) SELECT r.id, jsonb_set(one.draft::jsonb, '{id}', "
        "to_jsonb(r.id))::json FROM runs r JOIN workflows one ON one.id = r.workflow_id "
        "WHERE r.id <> :id",
        "INSERT INTO workflow_versions SELECT r.id, 1, jsonb_set(one.definition::jsonb, '{id}', "
        "to_jsonb(r.id))::json FROM runs r JOIN workflow_versions one "
        "ON one.workflow_id = r.workflow_id WHERE r.id <> :id",
        "UPDATE runs SET workflow_id = id WHERE id <> :id",
    ):
        await runs.rows(query, id=UUID(run_id))
    await tidy(runs)
    for number in (1, 20, 50):
        ask = asking(runs, "/failures", limit=number)
        await measure(f"{number} runs of as many such workflows", ask, number)


async def writing(runs: Runs) -> None:
    """What the three indexes cost whoever saves a failure."""
    async with parts_of_engine() as parts:
        run_id = await ended(runs, parts, "service_failed", "service_failed", **RETRIED)
    names = ("ix_runs_failed", "ix_step_attempts_failed", "ix_step_attempts_failed_code")
    kept = [
        row[0]
        for name in names
        for row in await runs.rows("SELECT indexdef FROM pg_indexes WHERE indexname = :n", n=name)
    ]
    taken: dict[str, list[float]] = {"with": [], "without": []}
    for turn in range(10):
        for how in ("with", "without") if turn % 2 else ("without", "with"):
            for name, definition in zip(names, kept, strict=True):
                await runs.rows(f"DROP INDEX IF EXISTS {name}")
                if how == "with":
                    await runs.rows(definition)
            begun = time.perf_counter()
            await copy_run(runs, run_id, 2_000)
            taken[how].append((time.perf_counter() - begun) * 1000)
            await runs.rows("DELETE FROM runs WHERE id <> :id", id=UUID(run_id))
            await tidy(runs)
    for how, values in taken.items():
        print(f"saving 2,000 failed runs {how} the new indexes: {shown(values, 0)} ms", flush=True)


SCENARIOS = {f.__name__: f for f in (listing, steps, definitions, writing)}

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
