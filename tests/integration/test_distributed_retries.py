"""Retries with processes that crash, compete and lose Redis or PostgreSQL.

What the nodes did is counted in a file outside FlowForge. Runs.finish() checks after every run that
the events, the attempts and the saved state agree.
"""

import asyncio
import signal
from collections import Counter
from collections.abc import AsyncIterator
from contextlib import suppress
from typing import Any
from uuid import UUID

import pytest
from engines import ALL_DUE, Parts, Runs, chain, copy_run, fan_out, node, workflow
from helpers import published, start
from nodes import Outside, call
from outages import Gate, OwnRedis
from processes import Cluster, eventually

from flowforge_engine.config import EngineSettings
from flowforge_engine.monitoring import Happened
from flowforge_engine.stream import GROUP
from flowforge_shared.redis import create_redis

pytestmark = pytest.mark.usefixtures("nothing_remains", "retries_enabled")

ENDS = """
    SELECT outcome, final_reason FROM step_attempts WHERE run_id = :id AND node_id = 'call'
    ORDER BY attempt
"""
WAITING = "SELECT count(*) FROM steps WHERE state = 'waiting'"
WOKEN = (
    "SELECT count(*), count(DISTINCT (run_id, node_id, attempt)) FROM run_events WHERE type = :t"
)
FAILED, DONE, LOST = ("retry_scheduled", None), ("succeeded", None), ("lost", None)
SOON: dict[str, Any] = {"max_retries": 3, "jitter": "none", "initial_delay_seconds": 1}
# For tests that say themselves when the delay is over, so that a slow machine changes nothing.
LATER: dict[str, Any] = {"max_retries": 1, "jitter": "none", "initial_delay_seconds": 60}


def one(*starts: str, kind: str = "call", **retry: Any) -> dict[str, Any]:
    failing = call("call", *starts, kind=kind, **(retry or SOON))
    return workflow(failing, node("after"), edges=["start call", "call after"])


def many(width: int, *starts: str, **retry: Any) -> dict[str, Any]:
    names = [f"c{number:04}" for number in range(width)]
    nodes = [call(name, *starts, **(retry or SOON)) for name in names]
    return workflow(*nodes, edges=[f"start {name}" for name in names])


async def ends(runs: Runs, run_id: str) -> list[tuple[Any, ...]]:
    return await runs.rows(ENDS, id=UUID(run_id))


async def all_wait(runs: Runs, number: int) -> None:
    async def reached() -> bool:
        return await runs.rows(WAITING) == [(number,)]

    await runs.wait(reached, 60)


@pytest.fixture
async def redis(engine_settings: EngineSettings) -> AsyncIterator[Any]:
    async with create_redis(engine_settings) as client:
        yield client


# T-4 and T-5


async def test_a_worker_crashes_during_a_retry(
    cluster: Cluster, runs: Runs, outside: Outside
) -> None:
    """The lost attempt is repeated without a delay, and uses up no retry."""
    await cluster.orchestrator()
    run_id = await runs.submit(one("service_failed", "die"))
    victim = await cluster.worker("victim")
    assert await asyncio.wait_for(victim.process.wait(), 20) == -signal.SIGKILL
    await cluster.worker("other")
    assert await runs.finish(run_id) == "succeeded"
    assert await ends(runs, run_id) == [FAILED, LOST, DONE]
    step = await runs.step(run_id, "call")
    assert (step["attempt"], step["retries"]) == (3, 1)
    assert outside.workers == {"victim": 2, "other": 1}
    pause = await runs.rows(
        "SELECT extract(epoch FROM next.started_at - lost.finished_at)::float "
        "FROM step_attempts lost JOIN step_attempts next USING (run_id, node_id) "
        "WHERE lost.outcome = 'lost' AND next.attempt = 3"
    )
    assert pause[0][0] < 0.9  # The delay before a retry would be at least a second.


async def test_workers_crash_again_and_again(
    cluster: Cluster, runs: Runs, outside: Outside
) -> None:
    """In turn with failures. The third loss ends the step, although retries are left."""
    await cluster.orchestrator()
    run_id = await runs.submit(
        one("die", "service_failed", "die", "service_failed", "die", max_retries=9)
    )
    for number in range(3):
        victim = await cluster.worker(f"victim-{number}")
        while victim.process.returncode is None:
            await runs.rows(ALL_DUE)
            await asyncio.sleep(0.05)
    assert await runs.finish(run_id) == "failed"
    assert await ends(runs, run_id) == [
        LOST, FAILED, LOST, FAILED, ("failed", "losses_exhausted"),
    ]  # fmt: skip
    assert outside.of(run_id, "call") == 5


# T-6


@pytest.mark.parametrize("ending", ["die", "hang", "break"])
async def test_nobody_knows_whether_there_was_an_effect(
    cluster: Cluster, runs: Runs, outside: Outside, ending: str
) -> None:
    """The node has effects, so it is never started twice, whatever the workflow says."""
    await cluster.orchestrator()
    policy = {"max_retries": 10, "on": ["timeout", "service_failed", "node_failed"]}
    run_id = await runs.submit(one(ending, kind="charge", **policy))
    first = await cluster.worker("first", ENGINE_STEP_TIMEOUT_SECONDS="0.5")
    if ending == "die":
        await first.process.wait()
    await cluster.worker("second")
    assert await runs.finish(run_id) == "failed"
    ((outcome, reason),) = await ends(runs, run_id)
    assert (outcome, reason) == ("failed", "outcome_unknown")
    assert outside.starts == {f"{run_id}/call": 1}


# T-7 with processes: the worker dies around the commit that plans the retry


@pytest.mark.parametrize(
    ("point", "expected"), [("before retry", [LOST, DONE]), ("after retry", [FAILED, DONE])]
)
async def test_a_worker_dies_while_it_reports_a_failure(
    cluster: Cluster, runs: Runs, outside: Outside, point: str, expected: list[Any]
) -> None:
    """What wasn't committed is unknown, so the attempt is lost. What was committed counts."""
    await cluster.orchestrator()
    run_id = await runs.submit(one("service_failed"))
    victim = await cluster.worker("victim", point, "call")
    assert await asyncio.wait_for(victim.process.wait(), 20) == -signal.SIGKILL
    await cluster.worker("other")
    assert await runs.finish(run_id) == "succeeded"
    assert await ends(runs, run_id) == expected
    assert (await runs.step(run_id, "call"))["retries"] == expected.count(FAILED)
    assert outside.of(run_id, "call") == 2


# T-8, T-13


async def test_two_active_orchestrators_wake_each_step_once(
    cluster: Cluster, runs: Runs, outside: Outside, engine_settings: EngineSettings
) -> None:
    """As if the leadership had failed completely. It saves work, and isn't needed."""
    await cluster.workers(2)
    pairs = [Parts(runs.database, engine_settings) for _ in range(2)]

    async def lead(parts: Parts) -> None:
        while True:
            await asyncio.gather(
                parts.orchestrator.work(), parts.orchestrator.recover(), parts.dispatcher.work()
            )
            await asyncio.sleep(0.005)

    leading = [asyncio.create_task(lead(parts)) for parts in pairs]
    ids = [await runs.submit(many(20, "service_failed", "rate_limited")) for _ in range(5)]
    for run_id in ids:
        assert await runs.finish(run_id) == "succeeded"
    for task in leading:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
    assert min(parts.storage.monitor.total(Happened.RETRY_DUE) for parts in pairs) > 0
    for parts in pairs:
        await parts.close()
    assert await runs.rows(WOKEN, t="step_retry_due") == [(200, 200)]
    assert set(outside.starts.values()) == {3}
    assert len(outside.starts) == 100


async def test_the_orchestrator_is_killed_during_the_delay(
    cluster: Cluster, runs: Runs, outside: Outside
) -> None:
    first = await cluster.orchestrator("first")
    await cluster.worker("worker")
    run_id = await runs.submit(one("service_failed", **LATER))
    await runs.wait_for_step(run_id, "call", "waiting")
    await first.kill()
    await runs.rows(ALL_DUE)
    await asyncio.sleep(1)  # Nobody is there.
    assert (await runs.steps(run_id))["call"] == ("waiting", 1)
    await cluster.orchestrator("second")
    assert await runs.finish(run_id) == "succeeded"
    assert outside.of(run_id, "call") == 2


async def test_the_orchestrator_is_killed_while_it_wakes_steps(
    cluster: Cluster, runs: Runs, outside: Outside
) -> None:
    """Everything it has written disappears with it. The next one does all of it."""
    victim = await cluster.orchestrator("victim", "while waking")
    await cluster.worker("worker")
    ids = [await runs.submit(many(10, "service_failed", max_retries=1)) for _ in range(3)]
    assert await asyncio.wait_for(victim.process.wait(), 20) == -signal.SIGKILL
    woken = "SELECT count(*) FROM run_events WHERE type = 'step_retry_due'"
    assert await runs.rows(woken) == [(0,)]
    await cluster.orchestrator("second")
    for run_id in ids:
        assert await runs.finish(run_id) == "succeeded"
    assert set(outside.starts.values()) == {2}


async def test_the_orchestrator_freezes_while_it_wakes_steps(cluster: Cluster, runs: Runs) -> None:
    """It holds the locks of its runs. PostgreSQL ends its transaction, and another one goes on."""
    frozen = await cluster.orchestrator(
        "frozen", "while waking", FREEZE="once", DATABASE_TIMEOUT_SECONDS="1"
    )
    await cluster.worker("worker")
    run_id = await runs.submit(one("service_failed"))
    await eventually(lambda: frozen.is_frozen)
    await cluster.orchestrator("other")
    assert await runs.finish(run_id) == "succeeded"
    frozen.thaw()
    assert await runs.finish(await runs.submit(one("service_failed"))) == "succeeded"
    assert await runs.rows(WOKEN, t="step_retry_due") == [(2, 2)]


# T-11


async def test_redis_loses_everything_while_steps_wait(
    cluster: Cluster, runs: Runs, own_redis: OwnRedis, outside: Outside
) -> None:
    """Redis knows nothing of a delay, so nothing about it can get lost there."""
    shared = {"REDIS_PORT": str(own_redis.port)}
    await cluster.orchestrator(**shared)
    await cluster.worker("worker", **shared)
    run_id = await runs.submit(many(5, "service_failed", **LATER))
    await all_wait(runs, 5)
    await asyncio.to_thread(own_redis.stop)
    await runs.rows(ALL_DUE)

    async def are_ready() -> bool:
        return await runs.rows("SELECT count(*) FROM steps WHERE state = 'ready'") == [(5,)]

    await runs.wait(are_ready)  # Waking doesn't need Redis.
    await asyncio.to_thread(own_redis.start)
    assert await runs.finish(run_id) == "succeeded"
    assert set(outside.starts.values()) == {2}


# T-12


async def begun(runs: Runs, outside: Outside, run_id: str) -> None:
    """The step is running a moment earlier. A worker that is cut off then executes nothing."""

    async def has_begun() -> bool:
        return outside.of(run_id, "call") == 1

    await runs.wait(has_begun)


async def test_postgresql_is_away_while_a_failure_is_reported(
    cluster: Cluster, runs: Runs, postgres_gate: Gate, outside: Outside
) -> None:
    """Shorter than the lease: the worker insists, and the failure counts once."""
    await cluster.orchestrator()
    await cluster.worker("cut-off", POSTGRES_PORT=str(postgres_gate.port), ENGINE_LEASE_SECONDS="6")
    body = workflow(call("call", "service_failed", seconds=0.5, **SOON), edges=["start call"])
    run_id = await runs.submit(body)
    await begun(runs, outside, run_id)
    postgres_gate.close()
    await asyncio.sleep(1.5)
    assert (await runs.steps(run_id))["call"] == ("running", 1)
    postgres_gate.open()
    assert await runs.finish(run_id) == "succeeded"
    assert await ends(runs, run_id) == [FAILED, DONE]
    assert outside.of(run_id, "call") == 2


async def test_a_failure_cannot_be_saved_in_time(
    cluster: Cluster, runs: Runs, postgres_gate: Gate, outside: Outside
) -> None:
    """Longer than the lease: the attempt is lost, and what the worker knew is given up."""
    await cluster.orchestrator()
    cut_off = await cluster.worker("cut-off", POSTGRES_PORT=str(postgres_gate.port))
    body = workflow(call("call", "service_failed", seconds=0.4, **SOON), edges=["start call"])
    run_id = await runs.submit(body)
    await begun(runs, outside, run_id)
    postgres_gate.close()
    await cluster.worker("other")
    assert await runs.finish(run_id) == "succeeded"
    await cut_off.until("Result given up, because the lease is over")
    postgres_gate.open()
    await cut_off.until("Working again")
    assert await ends(runs, run_id) == [LOST, DONE]
    assert outside.workers == {"cut-off": 1, "other": 1}


async def test_the_orchestrator_loses_postgresql_while_steps_wait(
    cluster: Cluster, runs: Runs, postgres_gate: Gate, outside: Outside
) -> None:
    orchestrator = await cluster.orchestrator(POSTGRES_PORT=str(postgres_gate.port))
    await cluster.worker("worker")
    run_id = await runs.submit(many(5, "service_failed", **LATER))
    await all_wait(runs, 5)
    postgres_gate.close()
    await runs.rows(ALL_DUE)
    await asyncio.sleep(1)
    assert await runs.rows(WAITING) == [(5,)]
    postgres_gate.open()
    assert await runs.finish(run_id) == "succeeded"
    assert set(outside.starts.values()) == {2}
    assert await orchestrator.stop() == 0


async def test_half_a_line_of_another_process_is_ignored(outside: Outside) -> None:
    """Otherwise a simulated node breaks, and its run fails for good: this happened in the CI."""
    for half in ("w", "worker-1", "worker-1 run/no"):
        outside.path.write_text(f"worker-0 run/node\n{half}")
        assert outside.starts == {"run/node": 1}
        assert outside.workers == {"worker-0": 1}


# T-14 in a smaller size, and T-15. The large one is a benchmark.


async def test_many_steps_become_due_at_the_same_moment(
    cluster: Cluster, runs: Runs, outside: Outside, redis: Any, engine_settings: EngineSettings
) -> None:
    """1,000 retries and four workers. Each is woken and executed once, and Redis stays small."""
    await cluster.orchestrator()
    await cluster.workers(4)
    ids = [await runs.submit(many(100, "service_failed", **LATER)) for _ in range(10)]
    await all_wait(runs, 1000)
    assert await runs.rows("SELECT DISTINCT parked FROM runs") == [(True,)]
    most = 0

    async def watch() -> None:
        nonlocal most
        while True:
            async with redis.pipeline(transaction=True) as commands:
                commands.xlen(engine_settings.engine_stream)
                commands.xpending(engine_settings.engine_stream, GROUP)
                messages, received = await commands.execute()
            most = max(most, messages - received["pending"])  # Those without a place yet.
            await asyncio.sleep(0.005)

    watching = asyncio.create_task(watch())
    await runs.rows(ALL_DUE)
    for run_id in ids:
        assert await runs.finish(run_id, 60) == "succeeded"
    watching.cancel()
    assert 0 < most <= 20
    assert await runs.rows(WOKEN, t="step_retry_due") == [(1000, 1000)]
    assert outside.starts.total() == 2000
    assert set(outside.starts.values()) == {2}
    assert len(outside.workers) == 4


# Decision 0012


async def test_new_runs_beside_many_due_retries(
    cluster: Cluster, runs: Runs, outside: Outside
) -> None:
    """They hardly wait, no more runs than allowed are active, and the orchestrator is killed.

    The deadline of one run passes while its due retry waits for a place.
    """
    first = await cluster.orchestrator("first", ENGINE_MAX_ACTIVE_RUNS="20")
    await cluster.workers(4)
    retries = await published(runs.api, one("service_failed", **LATER))
    ids = [(await start(runs.api, retries))["id"] for _ in range(300)]
    limited = one("service_failed", **LATER) | {"limits": {"deadline_seconds": 3600}}
    late = await runs.submit(limited)
    await all_wait(runs, 301)
    most = 0

    async def watch() -> None:
        nonlocal most
        query = "SELECT count(*) FROM runs WHERE state = 'running' AND NOT parked"
        while True:
            most = max(most, (await runs.rows(query))[0][0])
            await asyncio.sleep(0.005)

    watching = asyncio.create_task(watch())
    await runs.rows(ALL_DUE)
    last = "UPDATE steps SET retry_at = clock_timestamp() WHERE run_id = :id AND node_id = 'call'"
    await runs.rows(last, id=UUID(late))
    await runs.rows(
        "UPDATE runs SET deadline_at = now() + interval '1 s' WHERE id = :id", id=UUID(late)
    )
    small = await published(runs.api, chain(2))
    done = "SELECT count(*) FROM runs WHERE state = 'succeeded' AND id = ANY(:ids)"
    before = []
    for number in range(4):
        run_id = (await start(runs.api, small))["id"]
        assert await runs.finish(run_id, 15) == "succeeded"
        before.append((await runs.rows(done, ids=[UUID(id_) for id_ in ids]))[0][0])
        if number == 1:
            await first.kill()
            await cluster.orchestrator("second", ENGINE_MAX_ACTIVE_RUNS="20")
    assert before[-1] < 300, "the new runs were done before the retries"
    for run_id in ids:
        assert await runs.finish(run_id, 60) == "succeeded"
    watching.cancel()
    assert 0 < most <= 20
    assert await runs.finish(late) == "failed"
    assert (await runs.read(late))["error_code"] == "deadline_exceeded"
    assert outside.of(late, "call") == 1
    assert await runs.rows(WOKEN, t="step_retry_due") == [(300, 300)]
    assert Counter(outside.starts.values()) == {2: 300, 1: 1}


# T-20, with the usual limit


async def test_a_new_run_beside_1001_waiting_ones(cluster: Cluster, runs: Runs) -> None:
    await cluster.orchestrator()
    await cluster.worker("worker")
    waiting = await runs.submit(one("service_failed", max_retries=1, initial_delay_seconds=300))
    await runs.wait_for_step(waiting, "call", "waiting")
    await runs.rows("UPDATE steps SET retry_at = now() + interval '1 h' WHERE state = 'waiting'")
    await copy_run(runs, waiting, 1000)
    assert await runs.rows("SELECT state, parked, count(*) FROM runs GROUP BY 1, 2") == [
        ("running", True, 1001)
    ]
    assert await runs.finish(await runs.submit(chain(2)), 5) == "succeeded"
    # The same for an orchestrator that starts only now, and checks what the last one left.
    await cluster.orchestrator("next")
    assert await runs.finish(await runs.submit(chain(2)), 5) == "succeeded"
    assert await runs.rows(WAITING) == [(1001,)]


# T-21


@pytest.mark.parametrize("workers", [1, 8])
async def test_a_retry_in_a_run_that_is_always_in_use(
    cluster: Cluster, runs: Runs, workers: int
) -> None:
    """Skipping locked runs would never reach this one: F-24."""
    names = [f"s{number:05}" for number in range(3000)]
    body = workflow(
        *(call(f"a{number}", *["service_failed"] * 9, max_retries=9) for number in range(6)),
        *map(node, names),
        edges=[f"start a{number}" for number in range(6)] + [f"start {name}" for name in names],
    )
    run_id = await runs.submit(body)
    await cluster.orchestrator(ENGINE_POLL_SECONDS="0.5")
    await cluster.workers(workers)
    await all_wait(runs, 6)
    await runs.rows("UPDATE steps SET retry_at = now() + interval '1 h' WHERE state = 'waiting'")
    due_now = """
        UPDATE steps SET retry_at = clock_timestamp()
        WHERE node_id = :name AND state = 'waiting' RETURNING retry_at
    """
    late = """
        SELECT extract(epoch FROM ready_at - :due)::float FROM steps
        WHERE node_id = :name AND ready_at > :due
    """
    for number in range(6):
        name = f"a{number}"
        ((due,),) = await runs.rows(due_now, name=name)
        await asyncio.sleep(2)
        woken = await runs.rows(late, due=due, name=name)
        assert woken, "not woken within two seconds"
        ((seconds,),) = woken
        assert seconds < 2
        # Its next failure plans another one, which isn't due before the end of the test.
        await runs.rows(
            "UPDATE steps SET retry_at = now() + interval '1 h' WHERE state = 'waiting'"
        )
    waiting = "SELECT count(*) FROM steps WHERE state = 'ready'"
    assert (await runs.rows(waiting))[0][0] > 100, "the run calmed down"
    assert (await runs.api.post(f"/runs/{run_id}/cancel")).status_code == 200
    assert await runs.finish(run_id) == "cancelled"


async def test_a_deadline_in_a_run_that_is_always_in_use(cluster: Cluster, runs: Runs) -> None:
    body = fan_out(3000) | {"schema_version": 2, "limits": {"deadline_seconds": 3600}}
    run_id = await runs.submit(body)
    await cluster.orchestrator(ENGINE_POLL_SECONDS="0.5")
    await cluster.workers(8)
    await eventually(lambda: cluster.executions.total() >= 100, 60)
    await runs.rows("UPDATE runs SET deadline_at = clock_timestamp()")
    assert await runs.finish(run_id, 5) == "failed"
    ((late, code),) = await runs.rows(
        "SELECT extract(epoch FROM finished_at - deadline_at)::float, error_code FROM runs"
    )
    assert (0 <= late < 2, code) == (True, "deadline_exceeded")


# T-28


async def test_a_node_that_hangs_is_tried_again(
    cluster: Cluster, runs: Runs, outside: Outside
) -> None:
    """Its thread can't be stopped. So it keeps its place, and the others go on beside it."""
    await cluster.orchestrator()
    worker = await cluster.worker(
        "worker",
        ENGINE_STEP_TIMEOUT_SECONDS="0.5",
        ENGINE_CONCURRENCY="4",
        ENGINE_SHUTDOWN_SECONDS="1",
    )
    policy = {**SOON, "on": ["timeout"]}
    run_id = await runs.submit(one("hang", "hang", **policy))
    other = await runs.submit(many(20, "service_failed"))
    assert await runs.finish(run_id) == "succeeded"
    assert await runs.finish(other) == "succeeded"
    assert await ends(runs, run_id) == [FAILED, FAILED, DONE]
    codes = await runs.rows(
        "SELECT DISTINCT error_code FROM step_attempts WHERE run_id = :id AND attempt < 3 "
        "AND node_id = 'call'",
        id=UUID(run_id),
    )
    assert codes == [("timeout",)]
    assert outside.of(run_id, "call") == 3
    assert await worker.stop() in (0, 1)  # It ends in time in spite of the threads.


# T-10


async def test_a_waiting_run_is_cancelled_beside_a_working_engine(
    cluster: Cluster, runs: Runs, outside: Outside
) -> None:
    await cluster.orchestrator()
    await cluster.workers(2)
    ids = [await runs.submit(many(10, "service_failed", **LATER)) for _ in range(4)]
    await all_wait(runs, 40)
    states = Counter[int]()
    for run_id in ids[:2]:
        states[(await runs.api.post(f"/runs/{run_id}/cancel")).status_code] += 1
    assert states == {200: 2}
    await runs.rows(ALL_DUE)
    for run_id, state in zip(
        ids, ["cancelled", "cancelled", "succeeded", "succeeded"], strict=True
    ):
        assert await runs.finish(run_id) == state
    by_run = Counter[str]()
    for operation, times in outside.starts.items():
        by_run[operation.split("/")[0]] += times
    assert [by_run[run_id] for run_id in ids] == [10, 10, 20, 20]
