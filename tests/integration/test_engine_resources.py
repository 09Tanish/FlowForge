"""Handlers that don't end, and runs that can't continue, must not use up the engine."""

import asyncio
import threading
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from conftest import Stack
from engines import Parts, Runs, chain, expire, hide_type, replacing, running
from processes import executions_in, start_process

from flowforge_engine.config import EngineSettings
from flowforge_engine.handlers import Task


async def test_abandoned_handlers_keep_their_places(
    runs: Runs, engine_settings: EngineSettings
) -> None:
    """Otherwise later steps would wait for a thread, and time out without having started."""
    settings = engine_settings.model_copy(
        update={"engine_concurrency": 2, "engine_step_timeout_seconds": 0.8}
    )
    active = most = 0
    lock = threading.Lock()

    def slow_at_first(task: Task) -> Mapping[str, Any]:
        nonlocal active, most
        with lock:
            active += 1
            most = max(most, active)
        if task.inputs["main"].get("slow"):
            time.sleep(1.2)
        with lock:
            active -= 1
        return {"main": 1}

    slow = [await runs.submit(chain(1), {"slow": True}) for _ in range(8)]
    good = await runs.submit(chain(1))
    async with running(settings, replacing(slow_at_first)):
        assert await runs.finish(good) == "succeeded"
        assert {await runs.finish(run_id) for run_id in slow} == {"failed"}
    assert most <= 2


async def test_many_unusable_runs_do_not_delay_the_others(
    runs: Runs, engine_settings: EngineSettings
) -> None:
    for _ in range(20):
        await hide_type(runs, await runs.submit(chain(1)))
    good = await runs.submit(chain(3))
    async with running(engine_settings):
        started = time.monotonic()
        assert await runs.finish(good) == "succeeded"
    assert time.monotonic() - started < 5


async def test_an_engine_full_of_hanging_handlers_restarts(
    runs: Runs, engine_settings: EngineSettings, stack: Stack, log: Path
) -> None:
    """No thread can be ended, so the process ends itself. It saved the failures before."""
    hanging = [await runs.submit(chain(1)) for _ in range(3)]
    limits = {"ENGINE_CONCURRENCY": "2", "ENGINE_STEP_TIMEOUT_SECONDS": "0.5"}
    process = await start_process(stack, log, "hang", **limits)
    assert await asyncio.wait_for(process.wait(), 20) == 1
    assert executions_in(log) == 2  # Never more than there are places.
    states = [(await runs.read(run_id))["state"] for run_id in hanging]
    assert states == ["failed", "failed", "running"]
    codes = await runs.rows("SELECT error_code FROM step_attempts WHERE error_code IS NOT NULL")
    assert codes == [("timeout",), ("timeout",)]
    async with running(engine_settings):  # What Compose does.
        assert await runs.finish(hanging[2]) == "succeeded"


async def test_a_hanging_handler_does_not_prevent_stopping(
    runs: Runs, stack: Stack, log: Path
) -> None:
    run_id = await runs.submit(chain(1))
    process = await start_process(stack, log, "hang", ENGINE_SHUTDOWN_SECONDS="0.5")
    await runs.wait_for_step(run_id, "s00000", "running")
    process.terminate()
    assert await asyncio.wait_for(process.wait(), 5) == 0


async def test_a_handler_that_was_given_up_cannot_disturb_the_next_attempt(
    runs: Runs, engine_settings: EngineSettings
) -> None:
    entered, leave = threading.Event(), threading.Event()

    def slow(task: Task) -> Mapping[str, Any]:
        entered.set()
        leave.wait(10)
        task.inputs["main"]["changed"] = "by the old attempt"
        return {"main": "old"}

    run_id = await runs.submit(chain(1), {"number": 1})
    old = Parts(runs.database, engine_settings, replacing(slow))
    new = Parts(runs.database, engine_settings)
    await old.orchestrator.start_next_run()
    await old.complete("start")
    await old.deliver()
    await old.close()
    await asyncio.to_thread(entered.wait, 5)
    await expire(runs)
    assert await new.orchestrator.end_next_lost_attempt()
    claim = await new.claim()
    await old.worker.renew()  # Learns that the attempt isn't its own any more.
    await asyncio.sleep(0.1)
    assert old.worker._tasks == {}
    assert len(old.worker._threads) == 1
    old.worker._loop.wake.clear()
    leave.set()
    await new.worker._handle(claim)
    await runs.wait(lambda: asyncio.sleep(0, not old.worker._threads))
    assert old.worker._loop.wake.is_set()  # The place is free again.
    assert (await runs.outputs(run_id))["s00000"] == {"number": 1}
    assert await runs.finish(run_id) == "succeeded"
