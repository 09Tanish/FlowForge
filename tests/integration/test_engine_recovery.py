"""Crashes, lost leases and outages. A crash is a real process that ends with SIGKILL."""

import asyncio
import signal
import sys
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from conftest import ROOT, Stack
from engines import Parts, Runs, chain, node, running, workflow
from httpx import AsyncClient

from flowforge_engine import worker as worker_module
from flowforge_engine.config import EngineSettings
from flowforge_engine.handlers import BUILTIN_HANDLERS, Handler, Task
from flowforge_engine.storage import UnusableRunError
from flowforge_engine.worker import LeaseOverError
from flowforge_shared.runs import Failure

PROCESS = ROOT / "tests" / "integration" / "engine_process.py"
ATTEMPTS = """
    SELECT attempt, outcome, error_code FROM step_attempts WHERE node_id = 's00001' ORDER BY attempt
"""


@pytest.fixture
def log(tmp_path: Path) -> Path:
    path = tmp_path / "executions"
    path.touch()
    return path


def executions_in(log: Path) -> int:
    return len(log.read_text().splitlines())


async def start_process(
    stack: Stack, log: Path, point: str, name: str = "s00001"
) -> asyncio.subprocess.Process:
    environment = {
        **stack.environment,
        "POSTGRES_DB": "engine_test",
        "ENGINE_POLL_SECONDS": "0.02",
        "ENGINE_LEASE_SECONDS": "1",
    }
    return await asyncio.create_subprocess_exec(
        sys.executable, str(PROCESS), point, name, str(log), env=environment
    )


@pytest.mark.parametrize(
    ("point", "executions", "attempts"),
    [
        # Nothing was saved, so the step was never started.
        ("before claim", 0, [(1, "succeeded", None)]),
        # The attempt is lost. Whether the node was executed can't be known.
        ("after claim", 0, [(1, "lost", "lease_lost"), (2, "succeeded", None)]),
        ("during execution", 1, [(1, "lost", "lease_lost"), (2, "succeeded", None)]),
        ("before result", 1, [(1, "lost", "lease_lost"), (2, "succeeded", None)]),
        # The result was saved, so it is kept and the step isn't repeated.
        ("after result", 1, [(1, "succeeded", None)]),
    ],
)
async def test_a_run_continues_after_a_crash(  # noqa: PLR0913 - the parts of the example
    runs: Runs,
    engine_settings: EngineSettings,
    stack: Stack,
    log: Path,
    *,
    point: str,
    executions: int,
    attempts: list[tuple[Any, ...]],
) -> None:
    run_id = await runs.submit(chain(4), {"kept": True})
    # For "during execution", the first node that passes through ends the process.
    target = "s00000" if point == "during execution" else "s00001"
    process = await start_process(stack, log, point, target)
    assert await asyncio.wait_for(process.wait(), 20) == -signal.SIGKILL
    before = await runs.rows("SELECT * FROM step_outputs ORDER BY node_id")
    # One execution of s00000 comes before the crash at s00001.
    assert executions_in(log) == executions + (point != "during execution")

    async with running(engine_settings):
        assert await runs.finish(run_id) == "succeeded"
    query = ATTEMPTS.replace("s00001", target)
    assert await runs.rows(query) == attempts
    after = await runs.rows("SELECT * FROM step_outputs ORDER BY node_id")
    assert [row for row in after if row in before] == before  # Accepted results are kept.
    assert (await runs.outputs(run_id))["s00003"] == {"kept": True}


async def test_a_run_that_ended_stays_as_it_is(
    runs: Runs, engine_settings: EngineSettings, stack: Stack, log: Path
) -> None:
    run_id = await runs.submit(chain(2))
    process = await start_process(stack, log, "after result")  # Of the last step.
    await process.wait()
    before = await runs.rows("SELECT * FROM run_events ORDER BY sequence")
    assert (await runs.read(run_id))["state"] == "succeeded"
    async with running(engine_settings):
        await asyncio.sleep(1.5)
    assert await runs.rows("SELECT * FROM run_events ORDER BY sequence") == before


async def test_a_step_that_always_ends_the_engine_fails_in_the_end(
    runs: Runs, engine_settings: EngineSettings, stack: Stack, log: Path
) -> None:
    run_id = await runs.submit(chain(2))
    for _ in range(3):
        process = await start_process(stack, log, "during execution")
        assert await asyncio.wait_for(process.wait(), 20) == -signal.SIGKILL
    async with running(engine_settings):
        assert await runs.finish(run_id) == "failed"
    query = ATTEMPTS.replace("s00001", "s00000")
    assert await runs.rows(query) == [
        (1, "lost", "lease_lost"),
        (2, "lost", "lease_lost"),
        (3, "failed", "recovery_limit_exceeded"),
    ]
    assert executions_in(log) == 3


async def test_a_step_with_outside_effects_is_not_repeated(
    runs: Runs, engine_settings: EngineSettings
) -> None:
    run_id = await runs.submit(chain(1))
    pass_through = BUILTIN_HANDLERS["core.pass_through", 1]
    handlers = {**BUILTIN_HANDLERS, ("core.pass_through", 1): Handler(pass_through.run, False)}
    parts = Parts(runs.database, engine_settings, handlers)
    await parts.orchestrator.start_next_run()
    await parts.complete("start")
    await parts.claim()
    await expire(runs)
    assert await parts.orchestrator.end_next_lost_attempt()
    assert await runs.finish(run_id) == "failed"
    step = await runs.step(run_id, "s00000")
    assert step["last_attempt"]["error"]["code"] == "outcome_unknown"


async def expire(runs: Runs) -> None:
    await runs.rows(
        "UPDATE step_attempts SET lease_expires_at = now() - interval '1 s' WHERE outcome IS NULL"
    )


async def test_a_late_result_never_replaces_a_newer_one(
    runs: Runs, engine_settings: EngineSettings
) -> None:
    run_id = await runs.submit(chain(1))
    slow, quick = Parts(runs.database, engine_settings), Parts(runs.database, engine_settings)
    await slow.orchestrator.start_next_run()
    await slow.complete("start")
    late = await slow.claim()
    await expire(runs)
    assert await quick.orchestrator.end_next_lost_attempt()
    # While nobody works on it, and while the second attempt does.
    await slow.worker.record(late, {"main": "late"}, None)
    newer = await quick.claim()
    assert (newer.node, newer.attempt) == ("s00000", 2)
    await slow.worker.record(late, {"main": "late"}, None)
    assert (await runs.steps(run_id))["s00000"] == ("running", 2)
    await quick.worker.record(newer, {"main": "accepted"}, None)
    accepted = await runs.rows("SELECT * FROM run_events ORDER BY sequence")
    await slow.worker.record(late, {"main": "late"}, None)
    await quick.worker.record(newer, {"main": "again"}, None)  # A duplicate.
    assert await runs.rows("SELECT * FROM run_events ORDER BY sequence") == accepted
    assert (await runs.outputs(run_id))["s00000"] == "accepted"
    assert await runs.finish(run_id) == "succeeded"


async def test_a_result_after_the_lease_counts_if_nobody_took_over(
    runs: Runs, engine_settings: EngineSettings
) -> None:
    run_id = await runs.submit(chain(1))
    parts = Parts(runs.database, engine_settings)
    await parts.orchestrator.start_next_run()
    await parts.complete("start")
    claim = await parts.claim()
    await expire(runs)
    await parts.worker.record(claim, {"main": 1}, None)
    assert not await parts.orchestrator.end_next_lost_attempt()
    assert await runs.finish(run_id) == "succeeded"


async def test_the_lease_of_a_long_step_is_renewed(
    runs: Runs, engine_settings: EngineSettings
) -> None:
    def slow(task: Task) -> Mapping[str, Any]:
        time.sleep(2.5)  # Longer than two leases.
        return {"main": task.inputs["main"]}

    run_id = await runs.submit(chain(1))
    handlers = {**BUILTIN_HANDLERS, ("core.pass_through", 1): Handler(slow, repeatable=True)}
    async with running(engine_settings, handlers), running(engine_settings, handlers):
        assert await runs.finish(run_id) == "succeeded"
    assert (await runs.steps(run_id))["s00000"] == ("succeeded", 1)


async def test_only_the_owner_renews_a_lease(runs: Runs, engine_settings: EngineSettings) -> None:
    await runs.submit(chain(1))
    parts = Parts(runs.database, engine_settings)
    await parts.orchestrator.start_next_run()
    claim = await parts.claim()
    waiting = asyncio.create_task(asyncio.sleep(60))
    parts.worker._tasks[claim] = waiting
    lease = "SELECT lease_expires_at FROM step_attempts"
    first = await runs.rows(lease)
    await parts.worker.renew()
    second = await runs.rows(lease)
    assert second > first
    parts.worker.owner = UUID(int=1)
    await parts.worker.renew()
    assert await runs.rows(lease) == second
    with pytest.raises(asyncio.CancelledError):  # Its result can't count any more.
        await waiting


async def test_stopping_waits_for_steps_in_progress(
    runs: Runs, engine_settings: EngineSettings
) -> None:
    def slow(task: Task) -> Mapping[str, Any]:
        time.sleep(0.6)
        return {"main": task.inputs["main"]}

    run_id = await runs.submit(chain(2))
    handlers = {**BUILTIN_HANDLERS, ("core.pass_through", 1): Handler(slow, repeatable=True)}
    async with running(engine_settings, handlers):
        await runs.wait_for_step(run_id, "s00000", "running")
    steps = await runs.steps(run_id)
    assert (steps["s00000"], steps["s00001"]) == (("succeeded", 1), ("ready", 0))
    async with running(engine_settings):
        assert await runs.finish(run_id) == "succeeded"


async def test_a_terminated_process_stops_by_itself(
    runs: Runs, engine_settings: EngineSettings, stack: Stack, log: Path
) -> None:
    run_id = await runs.submit(chain(3))
    process = await start_process(stack, log, "none")
    assert await runs.finish(run_id) == "succeeded"
    process.terminate()
    assert await asyncio.wait_for(process.wait(), 5) == 0


async def test_a_result_that_cannot_be_saved_fails_the_step(
    runs: Runs, engine_settings: EngineSettings, monkeypatch: pytest.MonkeyPatch
) -> None:
    save = worker_module.Worker.record

    async def refuse(self: Any, claim: Any, outputs: Any, failure: Failure | None) -> None:
        if claim.node == "s00000" and failure is None:
            raise ValueError("a private value")
        await save(self, claim, outputs, failure)

    monkeypatch.setattr(worker_module.Worker, "record", refuse)
    run_id = await runs.submit(chain(2))
    async with running(engine_settings):
        assert await runs.finish(run_id) == "failed"
    error = (await runs.step(run_id, "s00000"))["last_attempt"]["error"]
    assert error["code"] == "internal_error"
    assert "private" not in str(error)


async def test_a_worker_gives_up_when_its_lease_is_surely_over(
    runs: Runs, engine_settings: EngineSettings
) -> None:
    await runs.submit(chain(1))
    parts = Parts(runs.database, engine_settings)
    await parts.orchestrator.start_next_run()
    claim = await parts.claim()
    tries = 0

    async def unavailable() -> None:
        nonlocal tries
        tries += 1
        raise ConnectionRefusedError

    with pytest.raises(LeaseOverError):
        await parts.worker._insist(claim, unavailable)
    assert tries >= 2


async def test_a_run_that_cannot_continue_does_not_stop_the_others(
    runs: Runs, engine_settings: EngineSettings, caplog: pytest.LogCaptureFixture
) -> None:
    """Such as one with a node type that only a newer release knows, or with damaged rows."""
    newer, damaged, good = [await runs.submit(chain(2)) for _ in range(3)]
    change = "UPDATE workflow_versions SET definition = replace(definition::text, {}, {})::json"
    change += f" WHERE workflow_id = (SELECT workflow_id FROM runs WHERE id = '{newer}')"  # noqa: S608
    change = change.format("'core.pass_through'", "'core.future'")
    # Versions can't be changed, so the test has to switch their protection off.
    await runs.rows(f"DO $$ BEGIN SET LOCAL session_replication_role = replica; {change}; END $$")
    parts = Parts(runs.database, engine_settings)
    with pytest.raises(UnusableRunError):
        await parts.orchestrator.start_next_run()
    parts.storage.set_aside(UUID(newer))
    assert await parts.orchestrator.start_next_run()
    await runs.rows("DELETE FROM steps WHERE run_id = :id AND node_id = 'start'", id=UUID(damaged))
    async with running(engine_settings):
        assert await runs.finish(good) == "succeeded"
    assert (await runs.read(newer))["state"] == "pending"
    assert (await runs.read(damaged))["state"] == "running"
    assert caplog.text.count("This run can't be continued") == 2


async def test_after_a_start_unfinished_runs_are_completed(
    runs: Runs, engine_settings: EngineSettings
) -> None:
    """The state of an interrupted run is always complete, but the engine doesn't rely on it."""
    run_id = await runs.submit(chain(1))
    parts = Parts(runs.database, engine_settings)
    await parts.orchestrator.start_next_run()
    await parts.complete("start")
    await runs.rows("UPDATE steps SET state = 'pending' WHERE node_id = 's00000'")
    async with running(engine_settings):
        assert await runs.finish(run_id) == "succeeded"
    events = await runs.rows("SELECT type FROM run_events ORDER BY sequence")
    assert ("run_recovered",) in events


async def test_an_outage_of_the_database(
    runs: Runs, engine_settings: EngineSettings, stack: Stack
) -> None:
    def slow(task: Task) -> Mapping[str, Any]:
        time.sleep(0.05)
        return {"main": task.inputs["main"]}

    handlers = {**BUILTIN_HANDLERS, ("core.pass_through", 1): Handler(slow, repeatable=True)}
    body = workflow(
        *(node(f"s{i:05}") for i in range(60)),
        edges=["start s00000", *(f"s{i:05} s{i + 1:05}" for i in range(59))],
    )
    run_id = await runs.submit(body, {"kept": True})
    async with running(engine_settings, handlers):
        await runs.wait_for_step(run_id, "s00005", "succeeded")
        await asyncio.to_thread(stack.compose, "kill", "-s", "KILL", "postgres")
        await asyncio.sleep(1)
        await asyncio.to_thread(stack.compose, "up", "--wait", "postgres")
        assert await runs.finish(run_id, seconds=60) == "succeeded"
    assert (await runs.outputs(run_id))["s00059"] == {"kept": True}


async def test_cancelling_after_a_crash(
    runs: Runs, engine_settings: EngineSettings, api: AsyncClient
) -> None:
    run_id = await runs.submit(chain(2))
    crashed = Parts(runs.database, engine_settings)
    await crashed.orchestrator.start_next_run()
    claim = await crashed.claim()
    assert (await runs.api.post(f"/runs/{run_id}/cancel")).status_code == 200
    await expire(runs)
    async with running(engine_settings):
        await asyncio.sleep(0.5)
    await crashed.worker.record(claim, {"main": "late"}, None)
    assert await runs.finish(run_id) == "cancelled"
    assert await runs.outputs(run_id) == {}
