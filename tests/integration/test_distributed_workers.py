"""Several worker processes share the work, and every step has exactly one accepted attempt."""

import asyncio
import time
from collections import Counter
from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID

import pytest
from engines import Parts, Runs, chain, fan_out, node, workflow
from processes import Cluster, eventually

from flowforge_engine.config import EngineSettings
from flowforge_engine.messages import StepMessage
from flowforge_shared.redis import create_redis

OWNERS = """
    SELECT name, count(*) FROM step_attempts JOIN workers ON workers.id = lease_owner
    WHERE run_id = :id AND outcome = 'succeeded' GROUP BY name
"""


@pytest.fixture
async def redis(engine_settings: EngineSettings) -> AsyncIterator[Any]:
    async with create_redis(engine_settings) as client:
        yield client


async def _has_messages(redis: Any, stream: str) -> bool:
    return bool(await redis.xlen(stream))


async def attempts(runs: Runs, run_id: str) -> Counter[tuple[int, str | None]]:
    query = "SELECT attempt, outcome FROM step_attempts WHERE run_id = :id"
    return Counter((n, outcome) for n, outcome in await runs.rows(query, id=UUID(run_id)))


async def test_four_workers_share_one_run(cluster: Cluster, runs: Runs) -> None:
    await cluster.orchestrator()
    workers = await cluster.workers(4, HANDLER_SECONDS="0.1", ENGINE_CONCURRENCY="2")
    run_id = await runs.submit(fan_out(80))
    assert await runs.finish(run_id) == "succeeded"
    assert await attempts(runs, run_id) == {(1, "succeeded"): 81}
    done = {str(name): int(steps) for name, steps in await runs.rows(OWNERS, id=UUID(run_id))}
    assert sum(done.values()) == 81
    assert done.keys() == {worker.name for worker in workers}
    assert min(done.values()) >= 8  # Of about 20 for each.
    assert sum(cluster.executions.values()) == 80


async def test_many_runs_at_the_same_time(cluster: Cluster, runs: Runs) -> None:
    await cluster.orchestrator()
    await cluster.workers(3)
    bodies = [chain(5), fan_out(8), chain(1), fan_out(3)] * 5
    run_ids = [await runs.submit(body) for body in bodies]
    for run_id in run_ids:
        assert await runs.finish(run_id) == "succeeded"
        assert set(await attempts(runs, run_id)) == {(1, "succeeded")}
    assert sum(cluster.executions.values()) == 5 * (5 + 8 + 1 + 3)


async def test_a_slow_worker_does_not_hold_up_a_fast_one(cluster: Cluster, runs: Runs) -> None:
    await cluster.orchestrator()
    await cluster.worker("slow", HANDLER_SECONDS="0.7", ENGINE_CONCURRENCY="2")
    await cluster.worker("fast", HANDLER_SECONDS="0.01", ENGINE_CONCURRENCY="2")
    run_id = await runs.submit(fan_out(100))
    assert await runs.finish(run_id) == "succeeded"
    done = cluster.executions
    assert done.total() == 100
    assert 1 <= done["slow"] < done["fast"] / 3


# Without a signal, this orchestrator would look for steps only every ten seconds.
PATIENT = {"ENGINE_POLL_SECONDS": "10", "ENGINE_LEADER_SECONDS": "20"}


@pytest.mark.parametrize("body", [chain(20), fan_out(100)], ids=["next step", "refill"])
async def test_a_signal_wakes_the_dispatcher_of_another_process(
    cluster: Cluster, runs: Runs, body: dict[str, Any]
) -> None:
    """In a chain each result makes a step ready. Of 100 steps, only 20 may wait at a time."""
    run_id = await runs.submit(body)
    await cluster.orchestrator(**PATIENT)
    await cluster.worker("worker")
    await runs.wait_for_step(run_id, "s00000", "succeeded")
    begun = time.monotonic()
    assert await runs.finish(run_id) == "succeeded"
    assert time.monotonic() - begun < 5


async def test_without_signals_only_time_is_lost(cluster: Cluster, runs: Runs, redis: Any) -> None:
    """Neither side can use the key, because something else is there."""
    await redis.set("without:signal", "in the way")
    await cluster.orchestrator(ENGINE_STREAM="without")
    worker = await cluster.worker("worker", ENGINE_STREAM="without")
    run_id = await runs.submit(chain(20))
    assert await runs.finish(run_id) == "succeeded"
    assert await attempts(runs, run_id) == {(1, "succeeded"): 21}
    await worker.stop()
    assert worker.last["counts"]["signal_failed.ResponseError"] > 0


async def test_many_claims_of_the_same_step(runs: Runs, engine_settings: EngineSettings) -> None:
    run_id = await runs.submit(chain(1))
    workers = [Parts(runs.database, engine_settings) for _ in range(8)]
    await workers[0].orchestrator.start_next_run()
    message = StepMessage(run_id=UUID(run_id), node_id="start", attempt=1)
    claims = await asyncio.gather(*(parts.worker.claim(message) for parts in workers))
    assert sum(claim is not None for claim in claims) == 1
    counted: Counter[str] = Counter()
    for parts in workers:
        counted.update(parts.storage.monitor.summary())
        await parts.close()
    assert counted == {"claim_accepted": 1, "claim_refused.duplicate": 7}
    assert await attempts(runs, run_id) == {(1, None): 1}


async def test_copies_of_every_message_reach_several_workers(
    cluster: Cluster, runs: Runs, redis: Any, engine_settings: EngineSettings
) -> None:
    await cluster.orchestrator()
    workers = await cluster.workers(3)
    run_id = await runs.submit(chain(25))
    copied: set[str] = set()
    while not await runs.has_ended(run_id):
        for entry, fields in await redis.xrange(engine_settings.engine_stream):
            if entry not in copied:
                for _ in range(4):
                    copied.add(await redis.xadd(engine_settings.engine_stream, fields))
                copied.add(entry)
    assert await runs.finish(run_id) == "succeeded"
    assert await attempts(runs, run_id) == {(1, "succeeded"): 26}
    assert cluster.executions.total() == 25
    for worker in workers:
        await worker.stop()
    refused = sum(w.last["counts"].get("claim_refused.duplicate", 0) for w in workers)
    assert refused > 0
    assert sum(worker.last["counts"].get("claim_accepted", 0) for worker in workers) == 26


async def test_a_result_that_arrives_after_another_worker_took_over(
    cluster: Cluster, runs: Runs
) -> None:
    """The process was frozen, so it couldn't renew its lease and doesn't know about it."""
    await cluster.orchestrator()
    old = await cluster.worker("old", HANDLER_SECONDS="0.4", ENGINE_CONCURRENCY="1")
    run_id = await runs.submit(chain(3), {"kept": True})
    await runs.wait_for_step(run_id, "s00001", "running")
    old.freeze()
    await cluster.worker("new")
    assert await runs.finish(run_id) == "succeeded"
    before = await runs.rows("SELECT * FROM step_outputs ORDER BY node_id")
    events = await runs.rows("SELECT count(*) FROM run_events")
    old.thaw()
    await eventually(
        lambda: bool(
            old.said("Result given up, because the lease is over")
            + old.said("Step is no longer needed")
            + old.said("Result ignored")
        )
    )
    assert await old.stop() == 0
    assert await runs.rows("SELECT * FROM step_outputs ORDER BY node_id") == before
    assert await runs.rows("SELECT count(*) FROM run_events") == events
    assert await runs.finish(run_id) == "succeeded"
    assert await attempts(runs, run_id) == {
        (1, "succeeded"): 3,
        (1, "lost"): 1,
        (2, "succeeded"): 1,
    }


async def test_cancelling_while_many_workers_execute(cluster: Cluster, runs: Runs) -> None:
    await cluster.orchestrator()
    workers = await cluster.workers(3, HANDLER_SECONDS="0.3", ENGINE_CONCURRENCY="2")
    run_id = await runs.submit(fan_out(200))
    other = await runs.submit(chain(3))
    await eventually(lambda: cluster.executions.total() >= 12)
    response = await runs.api.post(f"/runs/{run_id}/cancel")
    assert response.json()["state"] == "cancelled"
    executed = cluster.executions.total()
    assert await runs.finish(other) == "succeeded"
    await asyncio.sleep(1)
    # At most the three steps of the other run, and none of this one.
    assert cluster.executions.total() <= executed + 3
    assert await runs.finish(run_id) == "cancelled"
    counted = (await runs.read(run_id))["step_counts"]
    assert counted.keys() == {"succeeded", "cancelled"}
    assert (await attempts(runs, run_id)).keys() <= {(1, "succeeded"), (1, "cancelled")}
    for worker in workers:
        assert await worker.stop() == 0


async def test_a_step_waits_for_a_worker_that_knows_its_type(cluster: Cluster, runs: Runs) -> None:
    await cluster.orchestrator()
    complete = await cluster.worker("complete")
    run_id = await runs.submit(chain(1))
    assert await runs.finish(run_id) == "succeeded"
    await complete.stop()  # During an update, for example.

    limited = await cluster.worker("limited", WITHOUT_PASS_THROUGH="yes")
    run_id = await runs.submit(chain(2))
    await limited.until("Claim declined", times=2)
    assert (await runs.steps(run_id))["s00000"] == ("ready", 0)
    assert (await runs.read(run_id))["state"] == "running"
    await cluster.worker("complete-again")
    assert await runs.finish(run_id) == "succeeded"
    assert await attempts(runs, run_id) == {(1, "succeeded"): 3}
    assert cluster.executions == {"complete": 1, "complete-again": 2}


async def test_an_older_worker_leaves_runs_alone_that_it_cannot_read(
    cluster: Cluster, runs: Runs
) -> None:
    """During an update, a workflow may have a node of which the older release knows nothing."""
    await cluster.orchestrator()
    older = await cluster.worker("older", WITHOUT_PASS_THROUGH="older release")
    run_id = await runs.submit(chain(2))
    await older.until("This run can't be continued")
    assert (await runs.steps(run_id))["start"] == ("ready", 0)
    readable = workflow(node("a", "constant", value=1), edges=["start a"])
    assert await runs.finish(await runs.submit(readable)) == "succeeded"
    await cluster.worker("current")
    assert await runs.finish(run_id) == "succeeded"
    assert await attempts(runs, run_id) == {(1, "succeeded"): 3}
    assert cluster.executions == {"current": 2}


async def test_messages_of_another_release(
    cluster: Cluster, runs: Runs, redis: Any, engine_settings: EngineSettings
) -> None:
    """A worker that can't read a message executes nothing. The step is sent again later."""
    await cluster.orchestrator()
    run_id = await runs.submit(chain(1))
    await runs.wait_for_step(run_id, "start", "ready")
    stream = engine_settings.engine_stream
    await runs.wait(lambda: _has_messages(redis, stream))
    ((entry, fields),) = await redis.xrange(stream)
    await redis.xadd(stream, fields | {"v": "2"})
    await redis.xdel(stream, entry)
    worker = await cluster.worker("worker")
    await worker.until("Message refused")
    assert (await runs.steps(run_id))["start"] == ("ready", 0)
    assert await runs.finish(run_id) == "succeeded"


async def test_a_large_run_does_not_delay_small_ones(cluster: Cluster, runs: Runs) -> None:
    await cluster.orchestrator()
    await cluster.workers(2, HANDLER_SECONDS="0.01")
    large = await runs.submit(fan_out(3000))
    await runs.wait_for_step(large, "start", "succeeded")
    waited = []
    for _ in range(8):
        begun = time.monotonic()
        assert await runs.finish(await runs.submit(chain(2))) == "succeeded"
        waited.append(time.monotonic() - begun)
    counted = (await runs.read(large))["step_counts"]
    assert counted.get("ready", 0) > 1000, "the large run ended too early to prove anything"
    assert max(waited) < 4
    assert (await runs.api.post(f"/runs/{large}/cancel")).status_code == 200


async def test_no_more_runs_than_allowed_are_active(cluster: Cluster, runs: Runs) -> None:
    run_ids = [await runs.submit(chain(4)) for _ in range(12)]
    await cluster.orchestrator(ENGINE_MAX_ACTIVE_RUNS="3")
    await cluster.worker("worker", HANDLER_SECONDS="0.02")
    most = 0
    while not all([await runs.has_ended(run_id) for run_id in run_ids]):
        ((active,),) = await runs.rows("SELECT count(*) FROM runs WHERE state = 'running'")
        most = max(most, active)
    assert most == 3
    for run_id in run_ids:
        assert await runs.finish(run_id) == "succeeded"
    started = await runs.rows("SELECT id FROM runs ORDER BY started_at")
    assert [str(run_id) for (run_id,) in started] == run_ids  # The oldest first.


async def test_few_connections_are_enough(cluster: Cluster, runs: Runs) -> None:
    """More steps than connections: they wait for one, and nothing fails."""
    limits = {"ENGINE_CONCURRENCY": "16", "DATABASE_POOL_SIZE": "2", "HANDLER_SECONDS": "0.02"}
    await cluster.orchestrator()
    await cluster.workers(2, **limits)
    run_ids = [await runs.submit(fan_out(40)) for _ in range(4)]
    query = "SELECT application_name, count(*) FROM pg_stat_activity WHERE datname = current_database() GROUP BY 1"  # noqa: E501
    most: Counter[str] = Counter()
    while not all([await runs.has_ended(run_id) for run_id in run_ids]):
        most |= Counter({str(name): int(n) for name, n in await runs.rows(query)})
    assert most["flowforge-worker"] == 4
    assert most["flowforge-orchestrator"] <= 3  # One for each of its loops.
    assert most["flowforge-leadership"] == 1
    for run_id in run_ids:
        assert await runs.finish(run_id) == "succeeded"
        assert await attempts(runs, run_id) == {(1, "succeeded"): 41}
