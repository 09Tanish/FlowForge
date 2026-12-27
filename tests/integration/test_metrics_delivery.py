"""The numbers about Redis and the messages are those of what really happened."""

import asyncio
import time
from collections.abc import AsyncIterator
from uuid import UUID, uuid4

import pytest
from engines import Parts, Runs, chain, running
from outages import Gate, OwnRedis
from processes import eventually
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import TimeoutError as RedisTimeoutError

from flowforge_engine.config import EngineSettings
from flowforge_engine.messages import StepMessage
from flowforge_engine.stream import GROUP, TaskStream
from flowforge_shared import metrics


class Numbers:
    def __init__(self, active: metrics.Metrics) -> None:
        self._active = active

    def __call__(self, name: str, **labels: str) -> float:
        return self._active.registry.get_sample_value(f"flowforge_{name}", labels) or 0

    def phase(self, phase: str) -> tuple[float, float]:
        """How many, and how many seconds together."""
        name = "step_phase_seconds"
        return self(f"{name}_count", phase=phase), self(f"{name}_sum", phase=phase)

    def every(self, name: str) -> dict[tuple[str, ...], float]:
        """All series of a metric that aren't 0."""
        return {
            tuple(sample.labels.values()): sample.value
            for family in self._active.registry.collect()
            for sample in family.samples
            if sample.name == f"flowforge_{name}" and sample.value
        }


@pytest.fixture
async def numbers(engine_settings: EngineSettings, unused_tcp_port: int) -> AsyncIterator[Numbers]:
    settings = engine_settings.model_copy(update={"metrics_port": unused_tcp_port})
    async with metrics.measuring(settings, "all", "1"):
        assert metrics._active
        yield Numbers(metrics._active)


def patient(settings: EngineSettings) -> EngineSettings:
    """Nothing is sent again or taken over only because this computer is slow."""
    times = {"engine_reconcile_seconds": 60, "engine_redelivery_seconds": 60}
    return settings.model_copy(update=times)


async def prepared(runs: Runs, settings: EngineSettings) -> Parts:
    parts = Parts(runs.database, settings)
    while await parts.dispatcher.work():
        pass
    return parts


async def test_every_message_is_counted_once(
    runs: Runs, gated_settings: EngineSettings, own_redis: OwnRedis, numbers: Numbers
) -> None:
    started = time.monotonic()
    async with running(patient(gated_settings)):
        ids = [await runs.submit(chain(3)) for _ in range(3)]
        assert [await runs.finish(run_id) for run_id in ids] == ["succeeded"] * 3
        await eventually(lambda: numbers.every("redis_command_seconds_count")["acknowledge",] == 12)
    lasted = time.monotonic() - started
    assert numbers.every("messages_sent_total") == {("first",): 12}
    assert numbers.every("claims_total") == {("accepted",): 12}
    assert 1 <= numbers("redis_command_seconds_count", command="send") <= 13
    for phase in ("dispatch", "delivery"):
        count, seconds = numbers.phase(phase)
        assert count == 12
        assert 0 < seconds < 12 * lasted
    assert numbers.every("reconciliations_total") == {("nothing",): 1}
    # The worker may have asked for messages before there was a stream.
    assert numbers.every("messages_failed_total").keys() <= {("read", "missing")}
    assert numbers.every("messages_reclaimed_total") == {}
    assert numbers.every("dependency_outage_seconds_count") == {}
    assert numbers("dependency_up", dependency="redis") == 1


async def test_what_happens_to_messages_that_come_again(
    runs: Runs, gated_settings: EngineSettings, own_redis: OwnRedis, numbers: Numbers
) -> None:
    parts = await prepared(runs, gated_settings)
    run_id = await runs.submit(chain(1))
    await parts.orchestrator.start_next_run()
    await runs.rows("UPDATE steps SET ready_at = ready_at - interval '5 s'")
    await parts.dispatcher.work()
    count, seconds = numbers.phase("dispatch")
    assert count == 1
    assert 5 <= seconds < 7

    # Another worker receives it, and is gone. After a while it is taken over.
    lost = TaskStream(gated_settings, uuid4())
    await asyncio.sleep(0.3)
    before = time.monotonic()
    (delivery,) = await lost.read(5)
    assert before <= delivery.received_at <= time.monotonic()
    count, seconds = numbers.phase("delivery")
    assert count == 1
    assert 0.25 <= seconds < 2
    assert numbers.every("messages_reclaimed_total") == {}
    await asyncio.sleep(0.6)
    await parts.worker.work()
    assert numbers("messages_reclaimed_total") == 1
    await parts.worker.work()
    assert numbers.every("claims_total") == {("accepted",): 1}

    # One that is given back was neither lost nor delivered for the first time.
    messages = [StepMessage(run_id=UUID(run_id), node_id="start", attempt=n) for n in (1, 9)]
    assert await parts.stream.submit(messages) == [True, True]
    assert len(await lost.read(5)) == 2
    await lost.leave()
    await lost.close()
    await own_redis.client.xadd(gated_settings.engine_stream, {"v": "9"})
    while await own_redis.client.xlen(gated_settings.engine_stream):
        await parts.worker.work()
    assert numbers("messages_reclaimed_total") == 1
    assert numbers.phase("delivery")[0] == 4
    assert numbers.every("claims_total") == {
        ("accepted",): 1,
        ("duplicate",): 1,
        ("unknown_attempt",): 1,
    }
    assert numbers.every("messages_failed_total") == {("read", "refused"): 1}
    await parts.worker.finish(5)
    await parts.close()


async def test_a_lost_stream(
    runs: Runs, gated_settings: EngineSettings, own_redis: OwnRedis, numbers: Numbers
) -> None:
    parts = await prepared(runs, patient(gated_settings))
    name = gated_settings.engine_stream
    assert numbers.every("reconciliations_total") == {("nothing",): 1}
    await own_redis.client.xgroup_destroy(name, GROUP)
    assert await parts.stream.read(1) == []
    assert numbers.every("messages_failed_total") == {("read", "missing"): 1}
    assert await parts.dispatcher.work()
    assert numbers.every("reconciliations_total") == {("nothing",): 1, ("no_group",): 1}

    await runs.submit(chain(1))
    await parts.orchestrator.start_next_run()
    await own_redis.client.delete(name)
    assert await parts.dispatcher.work()
    assert numbers("messages_failed_total", step="send", reason="missing") == 1
    assert numbers.every("messages_sent_total") == {}
    while await parts.dispatcher.work():
        pass
    assert numbers.every("reconciliations_total") == {("nothing",): 2, ("no_group",): 1}
    assert numbers.every("messages_sent_total") == {("first",): 1}

    # Sent again after a while, which isn't the way from ready to sent any more.
    await runs.rows("UPDATE steps SET dispatched_at = dispatched_at - interval '1 h'")
    await parts.dispatcher.work()
    assert numbers.every("messages_sent_total") == {("first",): 1, ("again",): 1}
    assert numbers.phase("dispatch")[0] == 1

    await asyncio.sleep(0.01)
    parts.storage.settings = gated_settings.model_copy(update={"engine_reconcile_seconds": 0.001})
    parts.dispatcher._clean_at = 0
    await parts.dispatcher._clean()
    assert numbers("messages_expired_total") == 2
    assert numbers.every("dependency_outage_seconds_count") == {}, "a refusal is an answer"
    await parts.close()


async def test_redis_refuses_is_away_and_comes_back(
    runs: Runs,
    gated_settings: EngineSettings,
    own_redis: OwnRedis,
    redis_gate: Gate,
    numbers: Numbers,
) -> None:
    parts = await prepared(runs, patient(gated_settings))
    await runs.submit(chain(1))
    await parts.orchestrator.start_next_run()
    await own_redis.client.config_set("maxmemory", "1")
    try:
        assert not await parts.dispatcher.work()
    finally:
        await own_redis.client.config_set("maxmemory", "0")
    assert numbers.every("messages_failed_total") == {("send", "refused"): 1}
    assert numbers("dependency_up", dependency="redis") == 1
    await parts.dispatcher.work()
    (delivery,) = await parts.stream.read(1)
    sent = numbers("redis_command_seconds_count", command="send")

    await asyncio.to_thread(own_redis.stop)
    away = time.monotonic()
    unavailable = (RedisConnectionError, RedisTimeoutError)
    await runs.rows("UPDATE steps SET dispatched_at = NULL")
    with pytest.raises(unavailable):
        await parts.dispatcher.work()
    assert numbers("dependency_up", dependency="redis") == 0
    with pytest.raises(unavailable):
        await parts.stream.read(1)
    await parts.worker._acknowledge(delivery)
    signalling = asyncio.create_task(parts.worker.signal_regularly())
    parts.storage.dispatch.set()
    failed = {(step, "unavailable"): 1 for step in ("send", "read", "acknowledge", "signal")}
    await eventually(
        lambda: numbers.every("messages_failed_total") == failed | {("send", "refused"): 1}
    )
    signalling.cancel()
    assert numbers("redis_command_seconds_count", command="send") == sent + 1
    assert numbers.every("dependency_outage_seconds_count") == {}
    await asyncio.sleep(0.5)
    await asyncio.to_thread(own_redis.start)
    await parts.dispatcher.work()
    lasted = time.monotonic() - away
    assert numbers("dependency_up", dependency="redis") == 1
    assert numbers("dependency_outage_seconds_count", dependency="redis") == 1
    assert 0.5 <= numbers("dependency_outage_seconds_sum", dependency="redis") <= lasted
    await parts.close()
