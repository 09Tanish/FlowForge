"""What must hold whatever fails, under the conditions of decision 0008.

Runs.finish() replays the saved events through the core after each test, and compares the result
with the saved state.
"""

import asyncio
import random
from collections import Counter
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from time import monotonic
from typing import Any
from uuid import UUID

import pytest
from engines import Parts, Runs, chain, expire, node, replacing, running, workflow
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from flowforge_core.planning import StepSucceeded
from flowforge_core.states import ExecutionError
from flowforge_engine import worker as worker_module
from flowforge_engine.config import EngineSettings
from flowforge_engine.handlers import Task
from flowforge_shared import runs as runs_module

TERMINATE = """
    SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity
    WHERE datname = current_database() AND pid <> pg_backend_pid()
"""


async def prepare(runs: Runs, parts: Parts, length: int = 1) -> tuple[str, worker_module.Claim]:
    """A run whose first step after the start is claimed, but not executed."""
    run_id = await runs.submit(chain(length), {"kept": True})
    await parts.orchestrator.start_next_run()
    await parts.complete("start")
    return run_id, await parts.claim()


async def test_a_delayed_renewal(runs: Runs, engine_settings: EngineSettings) -> None:
    """It waits for a lock for longer than the lease.

    The lease counts from the moment of asking, so it is over again when the answer comes. The
    worker knows that. As nobody took over, the next renewal continues the attempt.
    """
    parts = Parts(runs.database, engine_settings)
    run_id, claim = await prepare(runs, parts)
    task = asyncio.create_task(asyncio.sleep(60))
    parts.worker._tasks[claim] = task
    async with runs.database.begin() as other:
        await other.execute(text("SELECT 1 FROM step_attempts WHERE outcome IS NULL FOR UPDATE"))
        renewing = asyncio.create_task(parts.worker.renew())
        await asyncio.sleep(1.3)
    await renewing
    over = "SELECT lease_expires_at < clock_timestamp() FROM step_attempts WHERE outcome IS NULL"
    assert await runs.rows(over) == [(True,)]
    assert parts.worker._ours_until[claim] < monotonic()
    await parts.worker.renew()
    assert await runs.rows(over) == [(False,)]
    assert not task.done()
    task.cancel()
    assert not await parts.orchestrator.end_next_lost_attempt()
    await parts.worker.record(claim, {"main": 1}, None)
    assert await runs.finish(run_id) == "succeeded"
    assert (await runs.steps(run_id))["s00000"] == ("succeeded", 1)


@pytest.mark.parametrize("other", ["recovery", "renewal"])
async def test_cancelling_at_the_same_time(
    runs: Runs, engine_settings: EngineSettings, other: str
) -> None:
    parts = Parts(runs.database, engine_settings)
    outcomes: Counter[str] = Counter()
    for number in range(20):
        run_id, claim = await prepare(runs, parts)
        task = asyncio.create_task(asyncio.sleep(60))
        parts.worker._tasks[claim] = task
        if other == "recovery":
            await expire(runs)
        action = {
            "recovery": parts.orchestrator.end_next_lost_attempt,
            "renewal": parts.worker.renew,
        }[other]

        # At first the other action is clearly earlier, and at the end the cancellation.
        lead = (number - 10) * 0.005

        async def cancel(run_id: str = run_id, wait: float = max(0, -lead)) -> int:
            await asyncio.sleep(wait)
            return (await runs.api.post(f"/runs/{run_id}/cancel")).status_code

        async def act(wait: float = max(0, lead), action: Any = action) -> None:
            await asyncio.sleep(wait)
            await action()

        status, _ = await asyncio.gather(cancel(), act())
        assert status == 200
        await parts.worker.renew()  # At the latest now the worker learns about it.
        await asyncio.gather(task, return_exceptions=True)
        assert task.cancelled()
        del parts.worker._tasks[claim]
        await parts.worker.record(claim, {"main": "late"}, None)
        assert not await parts.orchestrator.end_next_lost_attempt()
        assert await parts.next_claim() is None
        assert await runs.finish(run_id) == "cancelled"
        assert set(await runs.outputs(run_id)) == {"start"}
        ((outcome,),) = await runs.rows(
            "SELECT outcome FROM step_attempts WHERE run_id = :id AND node_id = 's00000'",
            id=UUID(run_id),
        )
        outcomes[outcome] += 1
    assert set(outcomes) == ({"lost", "cancelled"} if other == "recovery" else {"cancelled"})


@contextmanager
def failing_once(
    monkeypatch: pytest.MonkeyPatch, runs: Runs, *, committed: bool, error: Exception | None
) -> Iterator[None]:
    """Fail when the first result of s00000 is written, before or after its commit."""
    save, record = runs_module.save_event, worker_module.Worker.record
    failed = False

    async def save_event(session: Any, plan: Any, saved: Any, event: Any, **data: Any) -> Any:
        nonlocal failed
        result = await save(session, plan, saved, event, **data)
        is_target = isinstance(event, StepSucceeded) and event.node == "s00000"
        if is_target and not failed and not committed:
            failed = True
            if error:
                raise error
            async with runs.database.connect() as other:
                await other.execute(text(TERMINATE))
        return result

    async def record_result(self: Any, claim: Any, outputs: Any, failure: Any) -> None:
        nonlocal failed
        await record(self, claim, outputs, failure)
        if committed and not failed and claim.node == "s00000":
            failed = True
            raise ConnectionResetError  # The answer to the commit got lost.

    with monkeypatch.context() as patch:
        patch.setattr(worker_module, "save_event", save_event)
        patch.setattr(worker_module.Worker, "record", record_result)
        yield
    assert failed


@pytest.mark.parametrize("committed", [False, True], ids=["before commit", "after commit"])
async def test_the_connection_breaks_while_a_result_is_saved(
    runs: Runs, engine_settings: EngineSettings, monkeypatch: pytest.MonkeyPatch, *, committed: bool
) -> None:
    """PostgreSQL rolls back, or the engine can't know. Both ways the result is saved once."""
    parts = Parts(runs.database, engine_settings.model_copy(update={"engine_lease_seconds": 10}))
    run_id, claim = await prepare(runs, parts, length=2)
    with failing_once(monkeypatch, runs, committed=committed, error=None):
        await parts.worker._handle(claim)
    assert await runs.steps(run_id) == {
        "start": ("succeeded", 1),
        "s00000": ("succeeded", 1),
        "s00001": ("ready", 0),
    }
    await parts.complete("s00001")
    assert await runs.finish(run_id) == "succeeded"
    assert (await runs.outputs(run_id))["s00001"] == {"kept": True}


async def test_what_was_rolled_back_is_not_remembered(
    runs: Runs, engine_settings: EngineSettings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The next event gets the same number, but another process may save a different one."""
    parts = Parts(runs.database, engine_settings)
    other = Parts(runs.database, engine_settings)
    run_id, claim = await prepare(runs, parts, length=2)
    with failing_once(monkeypatch, runs, committed=False, error=None), pytest.raises(DBAPIError):
        await parts.worker.record(claim, {"main": 1}, None)
    await expire(runs)
    assert await other.orchestrator.end_next_lost_attempt()
    again = await parts.claim()
    assert (again.node, again.attempt) == ("s00000", 2)
    await parts.worker._handle(again)
    await parts.complete("s00001")
    assert await runs.finish(run_id) == "succeeded"
    assert (await runs.outputs(run_id))["s00001"] == {"kept": True}


async def test_a_rollback_leaves_no_part_of_a_result(
    runs: Runs, engine_settings: EngineSettings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Outputs, attempt, steps and event were written already when something fails."""
    parts = Parts(runs.database, engine_settings)
    run_id, claim = await prepare(runs, parts, length=2)
    with failing_once(monkeypatch, runs, committed=False, error=RuntimeError("private")):
        await parts.worker._handle(claim)
    assert await runs.finish(run_id) == "failed"
    assert set(await runs.outputs(run_id)) == {"start"}
    error = (await runs.step(run_id, "s00000"))["last_attempt"]["error"]
    assert error["code"] == "internal_error"


async def test_three_starts_at_most_in_a_row(runs: Runs, engine_settings: EngineSettings) -> None:
    parts = Parts(runs.database, engine_settings)
    run_id, claim = await prepare(runs, parts)
    claims = [claim]
    for _ in range(2):
        await expire(runs)
        assert await parts.orchestrator.end_next_lost_attempt()
        claims.append(await parts.claim())
    await expire(runs)
    assert await parts.orchestrator.end_next_lost_attempt()
    assert await parts.next_claim() is None
    before = await runs.rows("SELECT * FROM run_events ORDER BY sequence")
    for late in claims[:2]:
        await parts.worker.record(late, {"main": "late"}, None)
    with pytest.raises(ExecutionError, match="already ended differently"):
        await parts.worker.record(claims[2], {"main": "late"}, None)
    await parts.worker._handle(claims[2])  # The worker logs that, and saves nothing either.
    assert await runs.rows("SELECT * FROM run_events ORDER BY sequence") == before
    assert await runs.finish(run_id) == "failed"
    assert [claim.attempt for claim in claims] == [1, 2, 3]
    assert set(await runs.outputs(run_id)) == {"start"}


@pytest.mark.parametrize("seed", range(3))
async def test_everything_at_once(runs: Runs, engine_settings: EngineSettings, seed: int) -> None:
    """Two engines, broken connections, stolen leases and cancellations, all at random."""
    rng = random.Random(seed)  # noqa: S311 - not a secret
    executed: Counter[int] = Counter()

    def count(task: Task) -> Mapping[str, Any]:
        value = task.inputs["main"]
        executed[value["run"]] += 1
        return {"main": value}

    body = workflow(
        *(node(f"p{i}") for i in range(4)),
        node("join", "merge"),
        edges=[*(f"start p{i}" for i in range(4)), *(f"p{i} join" for i in range(4))],
    )
    ids = [await runs.submit(body, {"run": number}) for number in range(12)]
    settings = engine_settings.model_copy(update={"engine_max_attempts": 100})
    async with running(settings, replacing(count)), running(settings, replacing(count)):
        for _ in range(25):
            await asyncio.sleep(rng.random() * 0.15)
            choice = rng.random()
            if choice < 0.5:
                await expire(runs)
            elif choice < 0.8:
                await runs.rows(TERMINATE)
            else:
                await runs.api.post(f"/runs/{rng.choice(ids)}/cancel")
        states = [await runs.finish(run_id, seconds=60) for run_id in ids]
    assert set(states) <= {"succeeded", "cancelled"}
    for number, (run_id, state) in enumerate(zip(ids, states, strict=True)):
        if state == "succeeded":
            assert (await runs.outputs(run_id))["join"] == [{"run": number}] * 4
            assert executed[number] >= 4
