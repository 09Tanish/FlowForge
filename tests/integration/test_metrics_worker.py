"""What a worker measures about its own work."""

import asyncio
from collections.abc import AsyncIterator, Mapping
from threading import Event
from typing import Any

import pytest
from engines import Parts, Runs, chain, expire, fan_out, replacing
from measured import measured

from flowforge_core.failures import FailureCode, NodeError
from flowforge_engine.config import EngineSettings
from flowforge_engine.handlers import Task

pytestmark = pytest.mark.usefixtures("nothing_remains")

PASS = "core.pass_through@1"
PHASES = ("local", "claim", "load", "execute", "save")


@pytest.fixture
async def release() -> AsyncIterator[Event]:
    """Ends the handlers that would otherwise go on after the test."""
    event = Event()
    yield event
    event.set()


async def test_the_time_of_a_step_is_told_by_phase(
    runs: Runs, engine_settings: EngineSettings
) -> None:
    def handle(task: Task) -> Mapping[str, Any]:
        if task.operation.endswith("s00001"):
            raise NodeError(FailureCode.SERVICE_FAILED, "no")
        return {"main": 1}

    parts = Parts(runs.database, engine_settings, replacing(handle))
    with measured() as numbers:
        run_id = await runs.submit(chain(2))
        await parts.orchestrator.start_next_run()
        for _ in range(3):
            await parts.deliver()
            await asyncio.gather(*parts.worker._tasks.values())
            await asyncio.sleep(0)
        assert await runs.finish(run_id) == "failed"
        expected = {
            ("core.manual_start@1", "succeeded"): 1,
            (PASS, "succeeded"): 1,
            (PASS, "failed"): 1,
        }
        assert numbers["node_execution_seconds_count"] == expected
        assert numbers["step_phase_seconds_count"].items() >= {(p,): 3 for p in PHASES}.items()
        # The clock of a delivery begins when it is received, not when the computer started.
        assert numbers["step_phase_seconds_sum"][("local",)] < 5
    await parts.close()


async def test_a_handler_that_goes_on_is_measured_once(
    runs: Runs, engine_settings: EngineSettings, release: Event
) -> None:
    def handle(_: Task) -> Mapping[str, Any]:
        release.wait(20)
        return {"main": 1}

    settings = engine_settings.model_copy(
        update={"engine_step_timeout_seconds": 0.3, "engine_concurrency": 1}
    )
    with measured() as numbers:
        parts = Parts(runs.database, settings, replacing(handle))
        run_id = await runs.submit(chain(1))
        await parts.orchestrator.start_next_run()
        await parts.complete("start")
        await parts.deliver()
        assert numbers["worker_places"] == {(): 1}
        assert numbers["worker_places_used"] == {("step",): 1}
        assert await runs.finish(run_id) == "failed"
        await runs.wait(lambda: _is(parts.worker._tasks == {}), 5)
        assert numbers["worker_places_used"] == {("abandoned",): 1}
        assert numbers["handlers_abandoned_total"] == {(PASS,): 1}
        await asyncio.sleep(0.4)  # Longer than its patience, so that the worker is stuck.
        assert not await parts.worker.work()

        release.set()
        await runs.wait(lambda: _is(parts.worker.busy == 0), 5)
        measured_once = numbers["node_execution_seconds_count"]
        assert measured_once == {("core.manual_start@1", "succeeded"): 1, (PASS, "timeout"): 1}
        assert 0.3 <= numbers["node_execution_seconds_sum"][PASS, "timeout"] < 2
        await parts.worker.finish(0)
        assert numbers["worker_ends_total"] == {("stopped",): 1}
        assert numbers["worker_places"] == {}
    await parts.close()


async def test_a_worker_says_whether_it_was_stuck(
    runs: Runs, engine_settings: EngineSettings, release: Event
) -> None:
    def handle(_: Task) -> Mapping[str, Any]:
        release.wait(20)
        return {"main": 1}

    settings = engine_settings.model_copy(
        update={"engine_step_timeout_seconds": 0.2, "engine_concurrency": 1}
    )
    parts = Parts(runs.database, settings, replacing(handle))
    await runs.submit(chain(1))
    await parts.orchestrator.start_next_run()
    await parts.complete("start")
    await parts.deliver()
    await runs.wait(lambda: _is(parts.worker.is_stuck), 5)
    with measured() as numbers:
        await parts.worker.finish(0)
        assert numbers["worker_ends_total"] == {("stuck",): 1}
    await parts.close()


async def test_every_extension_of_a_lease_has_a_result(
    runs: Runs, engine_settings: EngineSettings, release: Event, monkeypatch: pytest.MonkeyPatch
) -> None:
    def handle(_: Task) -> Mapping[str, Any]:
        release.wait(20)
        return {"main": 1}

    settings = engine_settings.model_copy(update={"engine_lease_seconds": 60})
    with measured() as numbers:
        parts = Parts(runs.database, settings, replacing(handle))
        await runs.submit(fan_out(1))
        await parts.orchestrator.start_next_run()
        await parts.complete("start")
        await parts.deliver()
        name = "lease_renewals_total"
        await parts.worker.renew()
        assert numbers[name] == {("renewed",): 1}
        await expire(runs)
        assert await parts.orchestrator.end_next_lost_attempt()
        await parts.worker.renew()
        assert numbers[name] == {("renewed",): 1, ("gone",): 1}

        async def fail() -> None:
            raise OSError

        quick = settings.model_copy(update={"engine_lease_seconds": 0.3})
        monkeypatch.setattr(parts.storage, "settings", quick)
        monkeypatch.setattr(parts.worker, "renew", fail)
        renewing = asyncio.create_task(parts.worker.renew_regularly())
        await runs.wait(lambda: _is(numbers[name].get(("failed",), 0) >= 1), 5)
        renewing.cancel()
        # Nobody wanted its result any more, so its handler has no outcome.
        assert numbers["node_execution_seconds_count"] == {("core.manual_start@1", "succeeded"): 1}
    await parts.close()


async def _is(value: bool) -> bool:
    return value
