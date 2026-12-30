"""Steps of the same run are claimed together, and their results saved together."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import suppress
from uuid import UUID, uuid4

import pytest
from engines import Parts, Runs, fan_out, queued, using
from outages import OwnRedis

from flowforge_core.failures import FailureCode
from flowforge_engine.config import EngineSettings
from flowforge_engine.messages import StepMessage
from flowforge_engine.stream import Delivery
from flowforge_engine.worker import Claim
from flowforge_shared.runs import Failure

TRANSACTIONS = """
    SELECT node_id, outcome, xmin::text FROM step_attempts WHERE node_id <> 'start' ORDER BY node_id
"""


@pytest.fixture
async def parts(runs: Runs, engine_settings: EngineSettings) -> AsyncIterator[Parts]:
    parts = Parts(runs.database, engine_settings)
    yield parts
    await parts.close()


async def begun(runs: Runs, parts: Parts, steps: int) -> tuple[str, list[Claim]]:
    """A run of which some steps are executed at the same time, all by the same worker."""
    run_id = await runs.submit(fan_out(steps))
    await parts.orchestrator.start_next_run()
    await parts.complete("start")
    return run_id, [await parts.claim() for _ in range(steps)]


async def test_results_that_wait_together_are_saved_together(runs: Runs, parts: Parts) -> None:
    run_id, (first, second, third) = await begun(runs, parts, 3)
    broken = Failure(FailureCode.NODE_FAILED, "It failed.", uuid4())
    record = parts.worker.record
    async with using(runs, run_id):
        one = await queued(runs, record(first, {"main": 1}, None))
        two = asyncio.create_task(record(second, {"main": 2}, None))
        three = asyncio.create_task(record(third, {}, broken))
        await asyncio.sleep(0.2)
        assert not one.done()
    assert list(await asyncio.gather(one, two, three)) == ["succeeded", "succeeded", "failed"]
    rows = await runs.rows(TRANSACTIONS)
    assert sorted(str(outcome) for _, outcome, _ in rows) == ["failed", "succeeded", "succeeded"]
    assert len({transaction for *_, transaction in rows}) == 1
    assert not parts.worker._joining
    await runs.check(run_id)


@pytest.mark.parametrize("bad", [0, 1])
async def test_a_result_that_cannot_be_saved_harms_no_other(
    runs: Runs, parts: Parts, bad: int
) -> None:
    run_id, claims = await begun(runs, parts, 3)
    # Not JSON. Nodes can't return it, but nothing must depend on that.
    values = [object() if number == bad else number for number in range(3)]
    async with using(runs, run_id):
        tasks = [
            await queued(runs, parts.worker.record(claims[0], {"main": values[0]}, None)),
            *(
                asyncio.create_task(parts.worker.record(claim, {"main": value}, None))
                for claim, value in zip(claims[1:], values[1:], strict=True)
            ),
        ]
        await asyncio.sleep(0.2)
    results = await asyncio.gather(*tasks, return_exceptions=True)
    assert isinstance(results.pop(bad), Exception)
    assert results == ["succeeded", "succeeded"]
    assert not parts.worker._joining
    # Its own step can still end, as the worker does it in such a case.
    broken = Failure(FailureCode.INTERNAL_ERROR, "It could not be saved.", uuid4())
    assert await parts.worker.record(claims[bad], {}, broken) == "failed"
    await runs.check(run_id)


@pytest.mark.parametrize("cancelled", [0, 1])
async def test_a_cancelled_result_harms_no_other(runs: Runs, parts: Parts, cancelled: int) -> None:
    """As when the lease of one step is over while it waits."""
    run_id, claims = await begun(runs, parts, 3)
    async with using(runs, run_id):
        tasks = [await queued(runs, parts.worker.record(claims[0], {"main": 0}, None))]
        tasks += [
            asyncio.create_task(parts.worker.record(claim, {"main": 1}, None))
            for claim in claims[1:]
        ]
        await asyncio.sleep(0.2)
        gone = tasks.pop(cancelled)
        gone.cancel()
        with suppress(asyncio.CancelledError):
            await gone
    assert await asyncio.gather(*tasks) == ["succeeded", "succeeded"]
    assert not parts.worker._joining
    # Whether it was saved with the group doesn't matter: it counts once.
    await parts.worker.record(claims[cancelled], {"main": 1}, None)
    await runs.check(run_id)


async def delivered(parts: Parts) -> None:
    """Let the worker fetch what the dispatcher sends, without claiming anything yet."""
    while not parts.worker._received:
        await parts.dispatcher.work()
        await parts.worker.work()


async def test_steps_of_one_run_are_claimed_together(
    runs: Runs, gated_settings: EngineSettings, own_redis: OwnRedis
) -> None:
    parts = Parts(runs.database, gated_settings)
    run_id = await runs.submit(fan_out(3))
    await parts.orchestrator.start_next_run()
    await parts.complete("start")
    await delivered(parts)
    assert len(parts.worker._received) == 3
    assert await parts.worker.work()
    assert not parts.worker._received
    starts = await runs.rows(
        "SELECT node_id, xmin::text FROM run_events WHERE type = 'step_started' ORDER BY sequence"
    )
    assert [node for node, _ in starts] == ["start", *(f"s{i:05}" for i in range(3))]
    assert len({transaction for _, transaction in starts[1:]}) == 1
    await asyncio.gather(*parts.worker._tasks.values())
    assert await own_redis.client.xlen(gated_settings.engine_stream) == 0
    await runs.check(run_id)
    await parts.close()


@pytest.mark.parametrize("problem", ["already claimed", "a copy", "another run"])
async def test_an_unusual_message_holds_up_no_other(
    runs: Runs, gated_settings: EngineSettings, own_redis: OwnRedis, problem: str
) -> None:
    parts = Parts(runs.database, gated_settings)
    run_id = await runs.submit(fan_out(3))
    await parts.orchestrator.start_next_run()
    await parts.complete("start")
    await delivered(parts)
    received = parts.worker._received
    if problem == "already claimed":
        message = received[1].message
        assert message
        other = Parts(runs.database, gated_settings)
        claim = await other.worker.claim(message)
        assert claim
        await other.worker._handle(claim)
        await other.close()
    elif problem == "a copy":
        received.insert(1, received[0])
    else:
        second = await runs.submit(fan_out(1))
        await parts.orchestrator.start_next_run()
        first = StepMessage(run_id=UUID(second), node_id="start", attempt=1)
        received.insert(1, Delivery("0-1", first))
    while received:
        await parts.worker.work()
        await asyncio.gather(*parts.worker._tasks.values())
    assert await runs.read(run_id)
    steps = await runs.steps(run_id)
    assert {steps[f"s{i:05}"] for i in range(3)} == {("succeeded", 1)}
    await runs.check(run_id)
    await parts.close()
