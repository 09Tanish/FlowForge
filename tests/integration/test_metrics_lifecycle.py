"""What is counted when runs and steps change, compared with what PostgreSQL has saved."""

import asyncio
from collections import Counter
from contextlib import nullcontext
from typing import Any
from uuid import UUID, uuid4

import pytest
from engines import Parts, Runs, expire, hide_type, node, play, workflow
from measured import measured
from nodes import Outside, call
from sqlalchemy import text

from flowforge_core.planning import Decision, Execution, StepLost
from flowforge_core.states import RunState
from flowforge_engine.config import EngineSettings
from flowforge_engine.handlers import BUILTIN_HANDLERS
from flowforge_shared import runs as storage
from flowforge_shared.database import create_engine
from flowforge_shared.metric_catalogue import NODE_TYPES
from flowforge_shared.runs import lock_run, save_event

pytestmark = pytest.mark.usefixtures("nothing_remains", "retries_enabled")

BUSY, BAD = "service_failed", "authentication_failed"
STEPS = """
    WITH one AS (
        SELECT (node ->> 'type') || '@' || (node ->> 'type_version') AS type, steps.*
        FROM steps JOIN runs ON runs.id = run_id
        JOIN workflow_versions versions ON (versions.workflow_id, versions.version)
            = (runs.workflow_id, runs.workflow_version)
        CROSS JOIN json_array_elements(definition -> 'nodes') node
        WHERE node ->> 'id' = node_id
    )
"""
# The saved truth for each counter. All rows belong to this test, because `runs` begins empty.
SAVED = {
    "runs_created_total": """
        SELECT CASE WHEN recovers_run_id IS NULL THEN 'new' ELSE 'recovery' END FROM runs
    """,
    "runs_finished_total": """
        SELECT state, coalesce(error_code, CASE state WHEN 'failed' THEN 'step_failed'
            ELSE 'none' END) FROM runs WHERE finished_at IS NOT NULL
    """,
    "run_duration_seconds_count": """
        SELECT state FROM runs WHERE started_at IS NOT NULL AND finished_at IS NOT NULL
    """,
    "recovery_runs_finished_total": """
        SELECT state FROM runs WHERE recovers_run_id IS NOT NULL AND finished_at IS NOT NULL
    """,
    "steps_finished_total": """
        SELECT type, state FROM one
        WHERE state IN ('succeeded', 'failed', 'skipped', 'cancelled', 'reused')
    """,
    "step_attempts_total": """
        SELECT type, outcome FROM one JOIN step_attempts USING (run_id, node_id)
        WHERE outcome IS NOT NULL
    """,
    "steps_failed_total": """
        SELECT type, error_code, final_reason FROM one
        JOIN step_attempts USING (run_id, node_id) WHERE outcome = 'failed'
    """,
    "step_retries_total": """
        SELECT type, error_code FROM one
        JOIN step_attempts USING (run_id, node_id) WHERE outcome = 'retry_scheduled'
    """,
    "retried_steps_total": """
        SELECT type, state FROM one WHERE retries > 0 AND state IN ('succeeded', 'failed')
    """,
}


@pytest.fixture
def parts(runs: Runs, engine_settings: EngineSettings, outside: Outside) -> Parts:
    settings = engine_settings.model_copy(update={"engine_lease_seconds": 60})
    return Parts(runs.database, settings, {**BUILTIN_HANDLERS, **outside.handlers()})


async def saved(runs: Runs, name: str) -> dict[tuple[str, ...], int]:
    """How many rows there are of each kind. Types that this release doesn't have are `other`."""
    return Counter(
        tuple("other" if "@" in v and v not in NODE_TYPES else v for v in row)
        for row in await runs.rows(STEPS + SAVED[name])
    )


async def begin(runs: Runs, parts: Parts, body: dict[str, Any]) -> str:
    """A run whose first step has succeeded."""
    run_id = await runs.submit(body)
    assert await parts.orchestrator.start_next_run()
    await parts.complete("start")
    return run_id


async def cancel(runs: Runs, run_id: str) -> int:
    return (await runs.api.post(f"/runs/{run_id}/cancel")).status_code


async def everything_that_can_happen(runs: Runs, parts: Parts) -> None:
    # Succeeded after a retry and a skipped step, with a node that this release has not.
    fixed: dict[str, Any] = {"max_retries": 1, "jitter": "none"}
    branches = [
        node("value", "constant", value={"total": 1}),
        node("large", "condition", field="total", operator="greater_than", value=10),
        node("no"),
        node("yes"),
    ]
    edges = ["start value", "value large", "large:true yes", "large:false no"]
    await runs.submit(workflow(*branches, edges=edges))
    retried = [call("call", BUSY, **fixed), node("after")]
    await runs.submit(workflow(*retried, edges=["start call", "call after"]))
    # Failed at once, and without retries left. Both cancel what comes after.
    again = await runs.submit(
        workflow(call("call", BAD), node("after"), edges=["start call", "call after"])
    )
    exhausted = workflow(call("call", BUSY, BUSY, **fixed), edges=["start call"])
    for run_id in (await runs.submit(exhausted), again):
        assert await play(runs, parts, run_id) == "failed"
    # Continued: one step is reused.
    response = await runs.api.post(f"/runs/{again}/recovery", json={"confirm": []})
    assert response.status_code == 201, response.text
    assert await play(runs, parts, response.json()["id"]) == "succeeded"
    # Lost, and then started again.
    lost = await begin(runs, parts, workflow(node("one"), edges=["start one"]))
    await parts.claim()
    await expire(runs)
    assert await parts.orchestrator.end_next_lost_attempt()
    assert await play(runs, parts, lost) == "succeeded"
    # Expired and cancelled, each with one step in progress and one that hasn't started.
    two = workflow(node("one"), node("two"), edges=["start one", "one two"])
    late = await begin(runs, parts, two | {"schema_version": 2, "limits": {"deadline_seconds": 60}})
    await parts.claim()
    await runs.rows(
        "UPDATE runs SET deadline_at = now() WHERE deadline_at IS NOT NULL AND id = :i",
        i=UUID(late),
    )
    assert await parts.orchestrator.expire_next_run()
    assert await runs.finish(late) == "failed"
    unwanted = await begin(runs, parts, two)
    claim = await parts.claim()
    assert await cancel(runs, unwanted) == 200
    # Repeated and late reports change nothing, and so they aren't counted.
    assert await cancel(runs, unwanted) == 200
    await parts.worker.record(claim, {"main": 1}, None)
    # Cancelled before it began.
    assert await cancel(runs, await runs.submit(two)) == 200


async def test_every_number_is_what_was_saved(runs: Runs, parts: Parts) -> None:
    with measured() as numbers:
        await everything_that_can_happen(runs, parts)
        await counted(runs)
        for name in SAVED:
            truth = await saved(runs, name)
            assert truth, name
            assert numbers[name] == truth, name

        ((started, queued, lasted),) = await runs.rows(
            "SELECT count(started_at), sum(extract(epoch FROM started_at - created_at))::float, "
            "sum(extract(epoch FROM finished_at - started_at))::float FROM runs"
        )
        assert numbers["runs_started_total"] == {(): started}
        assert numbers["run_queue_seconds_count"] == {(): started}
        assert numbers["run_queue_seconds_sum"][()] == pytest.approx(queued, abs=0.05)
        assert sum(numbers["run_duration_seconds_sum"].values()) == pytest.approx(lasted, abs=0.05)
        ((due,),) = await runs.rows("SELECT count(*) FROM run_events WHERE type = 'step_retry_due'")
        assert numbers["step_retries_due_total"] == {(): due}
        assert numbers["retry_lag_seconds_count"] == {(): due}


async def counted(runs: Runs) -> None:
    """Wait for what is counted after a cancellation. Nobody else does."""

    async def is_done() -> bool:
        return not storage._counting

    await runs.wait(is_done, 5)


async def test_measuring_changes_nothing_that_is_saved(runs: Runs, parts: Parts) -> None:
    async def rows(measuring: bool) -> list[Any]:
        with measured() if measuring else nullcontext():
            await everything_that_can_happen(runs, parts)
            await counted(runs)
        found = []
        for table, order, unlike in (
            (
                "runs",
                "created_at",
                "{id,workflow_id,idempotency_key,recovers_run_id,origin_run_id,"
                "deadline_at,created_at,started_at,finished_at,claimed_at}",
            ),
            ("steps", "node_id", "{run_id,dispatched_at,ready_at,reused_from_run_id}"),
            (
                "step_attempts",
                "node_id, attempt",
                "{run_id,started_at,finished_at,lease_owner,lease_expires_at,error_reference}",
            ),
            ("run_events", "sequence", "{run_id,occurred_at}"),
        ):
            key = "id" if table == "runs" else "run_id"
            query = f"""
                SELECT (to_jsonb(one) - CAST('{unlike}' AS text[]))::text
                FROM {table} one JOIN runs ON runs.id = one.{key}
                ORDER BY runs.created_at, {", ".join(f"one.{c}" for c in order.split(", "))}
            """  # noqa: S608
            found.append(await runs.rows(query))
        await runs.rows("TRUNCATE runs CASCADE")
        return found

    without = await rows(False)
    assert all(without)
    assert await rows(True) == without


async def test_a_retry_is_late_by_the_time_until_it_is_ready(runs: Runs, parts: Parts) -> None:
    body = workflow(call("call", BUSY, max_retries=1), edges=["start call"])
    run_id = await begin(runs, parts, body)
    await parts.complete("call")
    await runs.rows("UPDATE steps SET retry_at = now() - interval '10 s' WHERE state = 'waiting'")
    with measured() as numbers:
        await parts.orchestrator.wake_due_steps()
        assert numbers["step_retries_due_total"] == {(): 1}
        assert 10 <= numbers["retry_lag_seconds_sum"][()] < 12
    assert (await runs.steps(run_id))["call"] == ("ready", 1)


async def test_what_is_not_committed_is_not_counted(runs: Runs, parts: Parts) -> None:
    body = workflow(node("one"), edges=["start one"])
    run_id = UUID(await begin(runs, parts, body))
    claim = await parts.claim()

    async def do_everything(*, fail: bool) -> None:
        async with parts.storage.transaction("save") as session:
            saved = await lock_run(session, run_id)
            await save_event(session, claim.plan, saved, StepLost("one", 1))
            await storage.cancel_run(session, run_id)
            await storage.create_run(session, claim.plan, run_input={}, key=str(uuid4()))
            if fail:
                raise RuntimeError

    names = ("step_attempts_total", "runs_finished_total", "runs_created_total")
    with measured() as numbers:
        with pytest.raises(RuntimeError):
            await do_everything(fail=True)
        assert not storage._counting
        assert [numbers[name] for name in names] == [{}] * 3
        await do_everything(fail=False)
        await counted(runs)
        assert [numbers[name] for name in names] == [
            {("core.pass_through@1", "lost"): 1},
            {("cancelled", "none"): 1},
            {("new",): 1},
        ]


async def test_very_many_cancellations_leave_the_connections_to_others(
    runs: Runs, parts: Parts, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = workflow(node("one"), edges=["start one"])
    count, at_once, most = storage._count_cancelled, 0, 0

    async def watched(*about: Any) -> None:
        nonlocal at_once, most
        at_once += 1
        most = max(most, at_once)
        await count(*about)
        at_once -= 1

    monkeypatch.setattr(storage, "_count_cancelled", watched)
    with measured() as numbers:
        ids = [await runs.submit(body) for _ in range(12)]
        assert await asyncio.gather(*(cancel(runs, run) for run in ids)) == [200] * 12
        await counted(runs)
        assert most == 1
        assert sum(numbers["steps_finished_total"].values()) == 24
        assert not [labels for labels in numbers["steps_finished_total"] if labels[0] == "other"]


async def test_counting_opens_no_connection_after_the_end(
    runs: Runs, engine_settings: EngineSettings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The process stops while it counts one run, and another one waits for it."""
    monkeypatch.setattr(storage, "_CANCELLED_TYPES", text("SELECT 'other', 0, 0 FROM pg_sleep(1)"))
    connected = "SELECT count(*) FROM pg_stat_activity WHERE application_name = 'ending'"
    engine = create_engine(engine_settings, "ending")
    nothing = Decision(Execution(RunState.CANCELLED, {}))
    with measured():
        for _ in range(2):
            storage._count_cancelled_later(engine, uuid4(), nothing)
        await asyncio.sleep(0.3)
        assert await runs.rows(connected) == [(1,)]
        await storage.close_database(engine)
        await asyncio.sleep(1.5)
        assert await runs.rows(connected) == [(0,)]


async def test_a_run_can_be_cancelled_whatever_happens_to_its_numbers(
    runs: Runs, parts: Parts, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first run has a type that this release lacks. For the second, PostgreSQL refuses."""
    body = workflow(node("one"), node("two"), edges=["start one", "one two"])
    with measured() as numbers:
        unknown = await runs.submit(body)
        await hide_type(runs, unknown)
        assert await cancel(runs, unknown) == 200
        await counted(runs)
        expected = {("core.manual_start@1", "cancelled"): 1, ("other", "cancelled"): 2}
        assert numbers["steps_finished_total"] == expected

        await begin(runs, parts, body)
        second = (await parts.claim()).run_id
        monkeypatch.setattr(storage, "_CANCELLED_TYPES", text("SELECT 1 / 0"))
        assert await cancel(runs, str(second)) == 200
        await counted(runs)
        assert numbers["steps_finished_total"][("other", "cancelled")] == 4
        assert numbers["step_attempts_total"][("other", "cancelled")] == 1
        assert numbers["runs_finished_total"] == {("cancelled", "none"): 2}
    assert await runs.finish(str(second)) == "cancelled"
