"""How much waits in Redis, whose turn it is, and that nothing blocks the way for good."""

import asyncio
import threading
import time
from collections import Counter
from collections.abc import Mapping
from typing import Any
from uuid import UUID, uuid4

import pytest
from engines import Parts, Runs, chain, fan_out, hide_type, replacing, running
from helpers import published, start
from outages import Gate, OwnRedis

from flowforge_engine.config import EngineSettings
from flowforge_engine.dispatcher import EXPIRY_INTERVALS
from flowforge_engine.handlers import Task
from flowforge_engine.messages import StepMessage
from flowforge_engine.stream import GROUP


async def waiting_in(own_redis: OwnRedis, settings: EngineSettings) -> list[tuple[str, str]]:
    """The run and the step of every message that is in the stream."""
    entries: Any = await own_redis.client.xrange(settings.engine_stream)
    return [(fields["run_id"], fields["node_id"]) for _, fields in entries]


async def opened(runs: Runs, settings: EngineSettings) -> Parts:
    parts = Parts(runs.database, settings)
    while await parts.dispatcher.work():
        pass
    return parts


async def begin(parts: Parts, runs: Runs, body: dict[str, Any], number: int = 1) -> list[str]:
    """Runs of which the start is done, so that the steps after it are ready."""
    workflow_id = await published(runs.api, body)
    ids = [str((await start(runs.api, workflow_id))["id"]) for _ in range(number)]
    while await parts.orchestrator.start_next_run():
        pass
    for run_id in ids:
        claim = await parts.worker.claim(
            StepMessage(run_id=UUID(run_id), node_id="start", attempt=1)
        )
        assert claim
        await parts.worker.record(claim, {"main": {}}, None)
    return ids


async def test_the_backlog_is_limited_and_shared_fairly(
    runs: Runs, gated_settings: EngineSettings, own_redis: OwnRedis
) -> None:
    settings = gated_settings.model_copy(
        update={
            "engine_dispatch_backlog": 10,
            "engine_dispatch_batch": 4,
            "engine_reconcile_seconds": 60,
        }
    )
    parts = await opened(runs, settings)
    (large,) = await begin(parts, runs, fan_out(200))
    while await parts.dispatcher.work():
        pass
    assert [step for _, step in await waiting_in(own_redis, settings)] == [
        f"s{number:05}" for number in range(10)
    ]
    # Small runs come later. As soon as there is room, it is theirs.
    small = await begin(parts, runs, fan_out(1), 6)
    assert not await parts.dispatcher.work()
    assert len(await waiting_in(own_redis, settings)) == 10
    for _ in range(12):  # Reads four, claims four, ...
        parts.worker._tasks.clear()
        await parts.worker.work()
    while await parts.dispatcher.work():
        pass
    runs_waiting = Counter(run_id for run_id, _ in await waiting_in(own_redis, settings))
    assert all(runs_waiting[run_id] == 1 for run_id in small)
    assert runs_waiting[large] <= 10 - len(small)
    for task in asyncio.all_tasks() - {asyncio.current_task()}:
        if "_handle" in repr(task):
            await task
    await parts.close()


async def test_equal_runs_get_equal_shares(
    runs: Runs, gated_settings: EngineSettings, own_redis: OwnRedis
) -> None:
    settings = gated_settings.model_copy(
        update={"engine_dispatch_backlog": 12, "engine_dispatch_batch": 5}
    )
    parts = await opened(runs, settings)
    await begin(parts, runs, fan_out(50), 3)
    while await parts.dispatcher.work():
        pass
    shares = Counter(run_id for run_id, _ in await waiting_in(own_redis, settings))
    assert sorted(shares.values()) == [4, 4, 4]
    await parts.close()


async def test_whoever_waits_longest_comes_first_among_very_many(
    runs: Runs, engine_settings: EngineSettings
) -> None:
    """More runs than the dispatcher looks at. Some of them must not always be left out."""
    changes = {"engine_dispatch_backlog": 2, "engine_dispatch_batch": 2}
    parts = Parts(runs.database, engine_settings.model_copy(update=changes))
    ids = sorted(await begin(parts, runs, chain(1), 10), reverse=True)
    claimed = "UPDATE runs SET claimed_at = now() + make_interval(secs => :place) WHERE id = :id"
    for place, run_id in enumerate(ids):
        await runs.rows(claimed, place=place, id=UUID(run_id))
    assert [str(step.message.run_id) for step in await parts.dispatcher.find()] == ids[:2]


async def test_a_large_run_beside_many_small_ones(
    runs: Runs, engine_settings: EngineSettings
) -> None:
    def slow(task: Task) -> Mapping[str, Any]:
        time.sleep(0.02)
        return {"main": task.inputs["main"]}

    large = await runs.submit(fan_out(600))
    async with running(engine_settings, replacing(slow)):
        await runs.wait_for_step(large, "s00010", "succeeded")
        workflow_id = await published(runs.api, chain(2))
        small = [str((await start(runs.api, workflow_id))["id"]) for _ in range(20)]
        for run_id in small:
            assert await runs.finish(run_id) == "succeeded"
        counts = (await runs.read(large))["step_counts"]
        assert counts["ready"] > 100, "the large run should still have a lot to do"
        assert await runs.finish(large, seconds=120) == "succeeded"


async def test_without_any_worker_the_stream_stays_small(
    runs: Runs, gated_settings: EngineSettings, own_redis: OwnRedis
) -> None:
    """Every step is sent again and again, and the old messages are removed."""
    interval = 0.3
    settings = gated_settings.model_copy(
        update={"engine_dispatch_backlog": 10, "engine_reconcile_seconds": interval}
    )
    parts = await opened(runs, settings)
    await begin(parts, runs, fan_out(50))
    most = 0
    deadline = time.monotonic() + 12 * interval
    while time.monotonic() < deadline:
        await parts.dispatcher.work()
        most = max(most, len(await waiting_in(own_redis, settings)))
        await asyncio.sleep(0.02)
    sent = parts.storage.monitor.counts
    assert sum(n for (what, _), n in sent.items() if what == "message_sent") > 80
    assert 10 <= most <= 10 * (EXPIRY_INTERVALS + 2)
    await parts.close()
    async with running(settings):
        await runs.wait(lambda: nothing_is_ready(runs))
    assert await runs.rows("SELECT max(attempt) FROM steps") == [(1,)]


async def nothing_is_ready(runs: Runs) -> bool:
    return await runs.rows("SELECT count(*) FROM steps WHERE state = 'ready'") == [(0,)]


async def test_a_worker_takes_no_more_than_it_has_places(
    runs: Runs, gated_settings: EngineSettings, own_redis: OwnRedis
) -> None:
    active = most = pending = 0
    all_places = threading.Barrier(3, timeout=20)  # Nobody continues before all are in use.

    def slow(_: Task) -> Mapping[str, Any]:
        nonlocal active, most
        active += 1
        most = max(most, active)
        all_places.wait()
        time.sleep(0.05)  # A fourth one would have the time to show up.
        active -= 1
        return {"main": 1}

    settings = gated_settings.model_copy(update={"engine_concurrency": 3})
    run_id = await runs.submit(fan_out(30))
    async with running(settings, replacing(slow)):
        while not await runs.has_ended(run_id):
            if await own_redis.client.exists(settings.engine_stream):
                group = await own_redis.group(settings.engine_stream)
                pending = max(pending, group["pending"] if group else 0)
        assert await runs.finish(run_id) == "succeeded"
    assert most == 3
    assert pending <= 3


async def test_invalid_and_outdated_messages_do_not_block_the_way(
    runs: Runs, gated_settings: EngineSettings, own_redis: OwnRedis
) -> None:
    settings = gated_settings.model_copy(update={"engine_dispatch_backlog": 5})
    async with running(settings):
        await runs.finish(await runs.submit(chain(1)))
    old = StepMessage(run_id=uuid4(), node_id="start", attempt=1).encode()
    async with own_redis.client.pipeline(transaction=False) as pipeline:
        for number in range(2000):
            pipeline.xadd(settings.engine_stream, old if number % 2 else {"what": "ever"})  # type: ignore[arg-type]
        await pipeline.execute()
    run_id = await runs.submit(chain(3))
    async with running(settings):
        assert await runs.finish(run_id) == "succeeded"
    assert await runs.rows("SELECT max(attempt) FROM steps") == [(1,)]


async def test_runs_that_cannot_continue_do_not_fill_the_backlog(
    runs: Runs, gated_settings: EngineSettings
) -> None:
    """Their steps are ready and stay so, as if nobody ever claimed them."""
    settings = gated_settings.model_copy(update={"engine_dispatch_backlog": 5})
    parts = Parts(runs.database, settings)
    unusable = await begin(parts, runs, chain(1), 20)
    for run_id in unusable:
        await hide_type(runs, run_id)
    good = await runs.submit(chain(3))
    async with running(settings):
        started = time.monotonic()
        assert await runs.finish(good) == "succeeded"
        assert time.monotonic() - started < 8
    assert {(await runs.read(run_id))["state"] for run_id in unusable} == {"running"}


async def test_an_outage_causes_no_busy_loop(
    runs: Runs, gated_settings: EngineSettings, redis_gate: Gate
) -> None:
    run_id = await runs.submit(chain(1))
    async with running(gated_settings):
        await runs.finish(run_id)
        redis_gate.close()
        before = redis_gate.connections
        next_run = await runs.submit(chain(1))
        await asyncio.sleep(4)
        assert 2 <= redis_gate.connections - before <= 10  # Two loops, after 1, 2 and 4 seconds.
        redis_gate.open()
        assert await runs.finish(next_run) == "succeeded"


async def test_late_bookkeeping_cannot_touch_a_newer_attempt(
    runs: Runs, gated_settings: EngineSettings
) -> None:
    """The dispatcher was slow, and in the meantime the attempt was lost."""
    run_id = await runs.submit(chain(1))
    parts = Parts(runs.database, gated_settings)
    await parts.orchestrator.start_next_run()
    (waiting,) = await parts.dispatcher.find()
    dispatched = "SELECT state, attempt, dispatched_at FROM steps WHERE node_id = 'start'"
    await parts.claim()
    await parts.dispatcher.record([waiting.message])
    assert await runs.rows(dispatched) == [("running", 1, None)]
    await runs.rows("UPDATE step_attempts SET lease_expires_at = now() - interval '1 s'")
    assert await parts.orchestrator.end_next_lost_attempt()
    await parts.dispatcher.record([waiting.message])
    assert await runs.rows(dispatched) == [("ready", 1, None)]
    (again,) = await parts.dispatcher.find()
    assert (again.message.attempt, again.again) == (2, False)
    await parts.dispatcher.record([again.message])
    ((state, attempt, sent),) = await runs.rows(dispatched)
    assert (state, attempt) == ("ready", 1)
    assert sent
    assert await parts.dispatcher.find() == []
    assert (await runs.api.post(f"/runs/{run_id}/cancel")).status_code == 200


async def test_bookkeeping_never_waits_for_a_lock(
    runs: Runs, gated_settings: EngineSettings
) -> None:
    """Waiting while it holds other rows could end in a deadlock with a result."""
    parts = Parts(runs.database, gated_settings)
    await begin(parts, runs, fan_out(3))
    messages = [step.message for step in await parts.dispatcher.find()]
    async with runs.database.begin() as other:
        await other.exec_driver_sql("SELECT 1 FROM steps WHERE node_id = 's00001' FOR UPDATE")
        async with asyncio.timeout(0.5):
            await parts.dispatcher.record(messages)
    sent = "SELECT node_id FROM steps WHERE dispatched_at IS NOT NULL AND state = 'ready'"
    assert sorted(await runs.rows(sent)) == [("s00000",), ("s00002",)]
    assert [step.message.node_id for step in await parts.dispatcher.find()] == ["s00001"]


async def test_names_of_old_consumers_are_removed(
    runs: Runs,
    gated_settings: EngineSettings,
    own_redis: OwnRedis,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("flowforge_engine.stream.CONSUMER_IDLE_SECONDS", 0.2)
    stream = gated_settings.engine_stream
    parts = await opened(runs, gated_settings)
    await own_redis.client.xadd(stream, {"a": "1"})
    await own_redis.client.xreadgroup(GROUP, "with a message", {stream: ">"})
    await own_redis.client.xreadgroup(GROUP, "without", {stream: ">"})
    await asyncio.sleep(0.3)
    await parts.stream.forget_consumers()
    names = [c["name"] for c in await own_redis.client.xinfo_consumers(stream, GROUP)]
    assert names == ["with a message"]
    await parts.close()
