"""Lost attempts of a run that is always in use: F-24, docs/reviews/f24-lock-starvation.md.

Nothing here depends on a pause that happens to be long enough. A test holds the lock on a run
itself, and continues when PostgreSQL reports who is waiting for it. PostgreSQL gives the lock to
those in the queue in the order of their arrival, and to nobody who only looks whether it is free.
"""

import asyncio
from collections.abc import AsyncIterator, Coroutine
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID

import pytest
from engines import Parts, Runs, chain, expire, fan_out, replacing, running
from losses import Losses
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from flowforge_core.planning import StepLost, StepStarted
from flowforge_engine.config import EngineSettings
from flowforge_engine.handlers import BUILTIN_HANDLERS, Handlers
from flowforge_engine.monitoring import Happened
from flowforge_engine.worker import Claim
from flowforge_shared.runs import Lease, lock_run, save_event

pytestmark = pytest.mark.usefixtures("nothing_remains")

LOCK = text("SELECT 1 FROM runs WHERE id = :id FOR UPDATE")
QUEUE = """
    SELECT count(*) FROM pg_stat_activity
    WHERE datname = current_database() AND wait_event_type = 'Lock'
"""
ENGINE = "flowforge-orchestrator"  # What its connections are called.
IN_TRANSACTION = """
    SELECT count(*) FROM pg_stat_activity
    WHERE datname = current_database() AND state LIKE 'idle in transaction%'
"""
OUTCOMES = """
    SELECT node_id, attempt, outcome, error_code FROM step_attempts
    WHERE run_id = :id AND node_id <> 'start' ORDER BY node_id, attempt
"""


# The recovery queues for a tenth of the time that a transaction may take. If that wasn't enough, it
# queues for a quarter of it the next time.
@pytest.fixture
def patient(engine_settings: EngineSettings) -> EngineSettings:
    """It queues for 6 seconds, which is long enough on any machine."""
    return engine_settings.model_copy(update={"database_timeout_seconds": 60})


@pytest.fixture
def impatient(engine_settings: EngineSettings) -> EngineSettings:
    """It queues for 0.2 seconds, and then for 0.5."""
    return engine_settings.model_copy(update={"database_timeout_seconds": 2})


@asynccontextmanager
async def using(runs: Runs, run_id: str) -> AsyncIterator[AsyncConnection]:
    """Hold the lock on a run, as a worker does that saves something."""
    async with runs.database.begin() as connection:
        await connection.execute(LOCK, {"id": UUID(run_id)})
        yield connection


async def queued[T](runs: Runs, action: Coroutine[Any, Any, T], place: int = 1) -> asyncio.Task[T]:
    """Begin something, and return when PostgreSQL has put it into the queue for the lock."""
    task = asyncio.create_task(action)

    async def is_waiting() -> bool:
        return task.done() or await runs.rows(QUEUE) == [(place,)]

    await runs.wait(is_waiting, 9)
    assert not task.done(), "it didn't wait for its turn"
    return task


async def lost_one(
    runs: Runs, parts: Parts, body: dict[str, Any] | None = None
) -> tuple[str, Claim]:
    """A run with one claimed step, whose lease is over."""
    run_id = await runs.submit(body or chain(1), {"kept": True})
    await parts.orchestrator.start_next_run()
    await parts.complete("start")
    claim = await parts.claim()
    await expire(runs)
    return run_id, claim


async def next_round(parts: Parts) -> None:
    """Whoever wasn't successful gets its next turn after the others, and after a pause."""
    assert not await parts.orchestrator.end_next_lost_attempt()


@asynccontextmanager
async def orchestrating(
    runs: Runs,
    settings: EngineSettings,
    caplog: pytest.LogCaptureFixture,
    handlers: Handlers = BUILTIN_HANDLERS,
) -> AsyncIterator[None]:
    """A real orchestrator, which has no lost attempts yet.

    After its start it needs each unfinished run once, and waits for it. That is over here.
    """
    caplog.set_level("INFO")
    await runs.rows("UPDATE step_attempts SET lease_expires_at = now() + interval '1 h'")

    async def has_checked() -> bool:
        return "Unfinished runs checked" in caplog.text

    settings = settings.model_copy(update={"engine_role": "orchestrator"})
    async with running(settings, handlers):
        await runs.wait(has_checked, 9)
        yield


@pytest.mark.parametrize("repeatable", [True, False], ids=["repeatable", "with effects"])
async def test_a_lost_attempt_in_a_run_that_is_never_free(
    runs: Runs,
    engine_settings: EngineSettings,
    caplog: pytest.LogCaptureFixture,
    *,
    repeatable: bool,
) -> None:
    """The defect as it is seen from outside: a real orchestrator, and users in turns.

    Each one leaves the run only when the next one waits already, for 40 turns at most. The pause
    is the usual one of the product. Without any, somebody who only looks whether the run is free
    would sometimes be lucky, in the moment between two turns.
    """
    settings = engine_settings.model_copy(update={"engine_poll_seconds": 0.5})
    handlers = replacing(lambda task: {"main": task.inputs["main"]}, repeatable=repeatable)
    run_id, _ = await lost_one(runs, Parts(runs.database, engine_settings, handlers))

    async def use(entered: asyncio.Event, leave: asyncio.Event) -> None:
        async with using(runs, run_id):
            entered.set()
            await leave.wait()

    def begin() -> tuple[asyncio.Event, asyncio.Event, asyncio.Task[None]]:
        entered, leave = asyncio.Event(), asyncio.Event()
        return entered, leave, asyncio.create_task(use(entered, leave))

    async def somebody_waits() -> bool:
        others = f"{QUEUE} AND application_name <> '{ENGINE}'"
        return await runs.rows(others) == [(1,)]

    async def is_noticed() -> bool:
        return await runs.rows(OUTCOMES, id=UUID(run_id)) != [("s00000", 1, None, None)]

    turns = 0
    async with orchestrating(runs, settings, caplog, handlers):
        entered, leave, user = begin()
        await entered.wait()
        await expire(runs)
        while turns < 40 and not await is_noticed():
            following = begin()
            await runs.wait(somebody_waits, 9)
            leave.set()
            await user
            entered, leave, user = following
            await entered.wait()
            turns += 1
        noticed = await is_noticed()  # While somebody still uses the run.
        leave.set()
        await user
    assert noticed, f"unnoticed while the run was used {turns} times in a row"
    ((_, _, *end),) = await runs.rows(OUTCOMES, id=UUID(run_id))
    assert end == (["lost", "lease_lost"] if repeatable else ["failed", "outcome_unknown"])


@pytest.mark.parametrize(
    ("repeatable", "outcome"),
    [(True, ("lost", "lease_lost")), (False, ("failed", "outcome_unknown"))],
    ids=["repeatable", "with effects"],
)
async def test_a_run_that_is_always_in_use(
    runs: Runs, patient: EngineSettings, *, repeatable: bool, outcome: tuple[str, str]
) -> None:
    """The same step by step. The recovery takes its place in the queue, and gets its turn."""
    handlers = replacing(lambda task: {"main": task.inputs["main"]}, repeatable=repeatable)
    parts = Parts(runs.database, patient, handlers)
    run_id, _ = await lost_one(runs, parts)
    enough = asyncio.Event()

    async def use_next() -> None:
        async with using(runs, run_id):
            await enough.wait()

    async with using(runs, run_id):
        recovery = await queued(runs, parts.orchestrator.end_next_lost_attempt())
        next_user = await queued(runs, use_next(), 2)
    assert await recovery
    # From the end of the lease until here, the run was in use without a gap.
    await runs.wait(lambda: is_used(runs))
    assert await runs.rows(OUTCOMES, id=UUID(run_id)) == [("s00000", 1, *outcome)]
    enough.set()
    await next_user
    if repeatable:
        await parts.complete("s00000")
    assert await runs.finish(run_id) == ("succeeded" if repeatable else "failed")
    assert len(await runs.rows(OUTCOMES, id=UUID(run_id))) == (2 if repeatable else 1)


async def is_used(runs: Runs) -> bool:
    return await runs.rows(IN_TRANSACTION) == [(1,)]


async def test_a_renewal_while_the_recovery_waits(runs: Runs, patient: EngineSettings) -> None:
    """Only what is seen with the lock counts, and not what the search has found before."""
    parts = Parts(runs.database, patient)
    run_id, claim = await lost_one(runs, parts)
    executing = asyncio.create_task(asyncio.sleep(60))
    parts.worker._tasks[claim] = executing
    async with using(runs, run_id):
        recovery = await queued(runs, parts.orchestrator.end_next_lost_attempt())
        await parts.worker.renew()  # It needs only the attempt, which nobody has locked.
    await recovery
    assert await runs.rows(OUTCOMES, id=UUID(run_id)) == [("s00000", 1, None, None)]
    assert not executing.done()
    executing.cancel()
    await parts.worker.record(claim, {"main": 1}, None)
    assert await runs.finish(run_id) == "succeeded"
    assert (await runs.steps(run_id))["s00000"] == ("succeeded", 1)


@pytest.mark.parametrize("first", ["result", "recovery"])
async def test_a_result_while_the_recovery_waits(
    runs: Runs, patient: EngineSettings, first: str
) -> None:
    """Whoever comes first in the queue decides, and the other one changes nothing."""
    parts = Parts(runs.database, patient)
    run_id, claim = await lost_one(runs, parts)
    actions = {
        "result": lambda: parts.worker.record(claim, {"main": "first"}, None),
        "recovery": parts.orchestrator.end_next_lost_attempt,
    }
    second = "recovery" if first == "result" else "result"
    async with using(runs, run_id):
        waiting = [
            await queued(runs, actions[first](), 1),
            await queued(runs, actions[second](), 2),
        ]
    await asyncio.gather(*waiting)
    if first == "recovery":
        again = await parts.claim()
        assert again.attempt == 2
        await parts.worker.record(claim, {"main": "late"}, None)
        await parts.worker.record(again, {"main": "second"}, None)
        await parts.worker.record(claim, {"main": "later"}, None)
    assert await runs.finish(run_id) == "succeeded"
    outputs = await runs.outputs(run_id)
    assert outputs["s00000"] == ("first" if first == "result" else "second")
    outcomes = [row[2] for row in await runs.rows(OUTCOMES, id=UUID(run_id))]
    assert outcomes == (["succeeded"] if first == "result" else ["lost", "succeeded"])


@pytest.mark.parametrize("first", ["cancellation", "recovery"])
async def test_a_cancellation_while_the_recovery_waits(
    runs: Runs, patient: EngineSettings, first: str
) -> None:
    parts = Parts(runs.database, patient)
    run_id, claim = await lost_one(runs, parts)

    async def cancel() -> None:
        assert (await runs.api.post(f"/runs/{run_id}/cancel")).status_code == 200

    actions = {"cancellation": cancel, "recovery": parts.orchestrator.end_next_lost_attempt}
    second = "recovery" if first == "cancellation" else "cancellation"
    async with using(runs, run_id):
        waiting = [
            await queued(runs, actions[first](), 1),
            await queued(runs, actions[second](), 2),
        ]
    await asyncio.gather(*waiting)
    ((_, _, outcome, _),) = await runs.rows(OUTCOMES, id=UUID(run_id))
    assert outcome == ("cancelled" if first == "cancellation" else "lost")
    # The run has ended, and nothing opens it again.
    before = await runs.rows("SELECT * FROM run_events ORDER BY sequence")
    assert not await parts.orchestrator.end_next_lost_attempt()
    assert await parts.next_claim() is None
    await parts.worker.record(claim, {"main": "late"}, None)
    assert await runs.rows("SELECT * FROM run_events ORDER BY sequence") == before
    assert await runs.finish(run_id) == "cancelled"


async def test_a_newer_attempt_while_the_recovery_waits(
    runs: Runs, patient: EngineSettings
) -> None:
    """Another orchestrator was quicker, and a worker has claimed the step again."""
    parts = Parts(runs.database, patient)
    run_id, claim = await lost_one(runs, parts)
    async with AsyncSession(runs.database) as session, session.begin():
        saved = await lock_run(session, UUID(run_id))
        recovery = await queued(runs, parts.orchestrator.end_next_lost_attempt())
        _, saved = await save_event(session, claim.plan, saved, StepLost("s00000", 1))
        newer, lease = StepStarted("s00000", 2), Lease(parts.worker.owner, 60)
        await save_event(session, claim.plan, saved, newer, lease=lease)
    await recovery
    assert await runs.rows(OUTCOMES, id=UUID(run_id)) == [
        ("s00000", 1, "lost", "lease_lost"),
        ("s00000", 2, None, None),
    ]
    again = Claim(claim.run_id, claim.plan, claim.node, 2, claim.sources)
    await parts.worker.record(again, {"main": 2}, None)
    assert await runs.finish(run_id) == "succeeded"


async def test_two_orchestrators_wait_for_the_same_run(runs: Runs, patient: EngineSettings) -> None:
    """During a change of the leadership, both may be at it. One of them finds nothing any more."""
    old, new = Parts(runs.database, patient), Parts(runs.database, patient)
    run_id, _ = await lost_one(runs, old)
    async with using(runs, run_id):
        waiting = [
            await queued(runs, old.orchestrator.end_next_lost_attempt(), 1),
            await queued(runs, new.orchestrator.end_next_lost_attempt(), 2),
        ]
    await asyncio.gather(*waiting)
    assert await runs.rows(OUTCOMES, id=UUID(run_id)) == [("s00000", 1, "lost", "lease_lost")]
    await new.complete("s00000")
    assert await runs.finish(run_id) == "succeeded"


async def test_many_attempts_need_only_one_turn(runs: Runs, patient: EngineSettings) -> None:
    """Each turn in the queue takes time. With one for each attempt, the last would wait long."""
    parts = Parts(runs.database, patient)
    run_id = await runs.submit(fan_out(12))
    await parts.orchestrator.start_next_run()
    await parts.complete("start")
    losses = Losses(runs, lease=0)
    await losses.lose(UUID(run_id), 12)
    async with using(runs, run_id):
        recovery = await queued(runs, parts.orchestrator.end_next_lost_attempt())
    await recovery
    outcomes = [row[2] for row in await runs.rows(OUTCOMES, id=UUID(run_id))]
    assert outcomes == ["lost"] * 12
    for number in range(12):
        await parts.complete(f"s{number:05}")
    assert await runs.finish(run_id) == "succeeded"


async def test_the_wait_has_a_limit(runs: Runs, impatient: EngineSettings) -> None:
    """Afterwards nothing is left: no transaction, no lock, and the run isn't set aside."""
    parts = Parts(runs.database, impatient)
    run_id, _ = await lost_one(runs, parts)
    async with using(runs, run_id):
        for _ in range(3):
            await (await queued(runs, parts.orchestrator.end_next_lost_attempt()))
            assert await runs.rows(QUEUE) == [(0,)]
            assert await runs.rows(IN_TRANSACTION) == [(1,)]  # This test.
            await next_round(parts)
    assert parts.storage.aside == []
    assert await runs.rows(OUTCOMES, id=UUID(run_id)) == [("s00000", 1, None, None)]
    assert await parts.orchestrator.end_next_lost_attempt()
    await parts.complete("s00000")
    assert await runs.finish(run_id) == "succeeded"


@pytest.mark.parametrize("table", ["steps", "step_attempts"])
async def test_the_wait_for_a_step_has_the_same_limit(
    runs: Runs, impatient: EngineSettings, table: str
) -> None:
    """Here the recovery holds the run already, so it keeps everybody else waiting too."""
    parts = Parts(runs.database, impatient)
    run_id, _ = await lost_one(runs, parts)
    async with runs.database.begin() as other:
        locking = f"SELECT 1 FROM {table} WHERE node_id = 's00000' FOR UPDATE"  # noqa: S608
        await other.execute(text(locking))
        await (await queued(runs, parts.orchestrator.end_next_lost_attempt()))
        async with using(runs, run_id):  # The run is free again.
            pass
    # It is no problem of this run, which would otherwise be left alone for a minute.
    assert parts.storage.aside == []
    await next_round(parts)
    assert await parts.orchestrator.end_next_lost_attempt()
    await parts.complete("s00000")
    assert await runs.finish(run_id) == "succeeded"


async def test_a_run_that_stays_locked_does_not_hold_up_the_others(
    runs: Runs, impatient: EngineSettings
) -> None:
    """It has waited longest, and gets its next turn after everybody else."""
    parts = Parts(runs.database, impatient)
    stuck, _ = await lost_one(runs, parts)
    others = [(await lost_one(runs, parts))[0] for _ in range(4)]
    async with using(runs, stuck):
        while await parts.orchestrator.end_next_lost_attempt():
            pass
        for run_id in others:
            assert await runs.rows(OUTCOMES, id=UUID(run_id)) == [
                ("s00000", 1, "lost", "lease_lost")
            ]
        assert await runs.rows(OUTCOMES, id=UUID(stuck)) == [("s00000", 1, None, None)]
        # It isn't forgotten either.
        await (await queued(runs, parts.orchestrator.end_next_lost_attempt()))
        await next_round(parts)
    assert await parts.orchestrator.end_next_lost_attempt()
    assert await runs.rows(OUTCOMES, id=UUID(stuck)) == [("s00000", 1, "lost", "lease_lost")]


async def test_new_losses_do_not_keep_a_run_from_its_next_turn(
    runs: Runs, impatient: EngineSettings
) -> None:
    """There is always something else to recover, so nobody may wait until there is nothing."""
    parts = Parts(runs.database, impatient)
    others = [await runs.submit(chain(1)) for _ in range(12)]
    for _ in others:
        await parts.orchestrator.start_next_run()
        await parts.complete("start")
    losses = Losses(runs, lease=0)
    stuck = others.pop()
    await losses.lose(UUID(stuck))
    async with using(runs, stuck):
        for run_id in others:
            await losses.lose(UUID(run_id))
            await parts.orchestrator.end_next_lost_attempt()
    counts = parts.storage.monitor.counts
    # Its turns alternate with those of the others, and all of them are needed for that.
    assert counts[Happened.RECOVERY_POSTPONED, ""] >= 3
    assert counts[Happened.ATTEMPT_LOST, "repeated"] >= 3
    while await parts.orchestrator.end_next_lost_attempt():
        pass
    assert counts[Happened.ATTEMPT_LOST, "repeated"] == 12


async def test_the_connection_ends_while_the_recovery_waits(
    runs: Runs, patient: EngineSettings
) -> None:
    parts = Parts(runs.database, patient)
    run_id, _ = await lost_one(runs, parts)
    async with using(runs, run_id):
        recovery = await queued(runs, parts.orchestrator.end_next_lost_attempt())
        await runs.rows(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE wait_event_type = 'Lock'"
        )
        with pytest.raises(DBAPIError):
            await recovery
    assert await runs.rows(OUTCOMES, id=UUID(run_id)) == [("s00000", 1, None, None)]
    assert await parts.orchestrator.end_next_lost_attempt()
    await parts.complete("s00000")
    assert await runs.finish(run_id) == "succeeded"


async def test_new_runs_start_while_the_recovery_waits(
    runs: Runs, patient: EngineSettings, caplog: pytest.LogCaptureFixture
) -> None:
    stuck, _ = await lost_one(runs, Parts(runs.database, patient))
    since = f"{QUEUE.replace('count(*)', 'xact_start')} AND application_name = '{ENGINE}'"

    async def waits() -> bool:
        return len(await runs.rows(since)) == 1

    async with orchestrating(runs, patient, caplog), using(runs, stuck):
        await expire(runs)
        await runs.wait(waits, 9)
        begun = await runs.rows(since)
        run_id = await runs.submit(chain(1))
        await runs.wait_for_step(run_id, "start", "ready")
        assert await runs.rows(since) == begun  # All that happened during one and the same wait.


async def test_a_queue_that_is_longer_than_the_first_wait(
    runs: Runs, impatient: EngineSettings
) -> None:
    """Otherwise a slow machine would have the defect again: always the same wait, always in vain.

    Whoever begins to wait gets the run after 0.35 seconds, which is between both limits.
    """
    parts = Parts(runs.database, impatient)
    run_id, _ = await lost_one(runs, parts)

    async def try_for_a_while() -> None:
        async with using(runs, run_id):
            recovery = await queued(runs, parts.orchestrator.end_next_lost_attempt())
            await asyncio.wait([recovery], timeout=0.35)
        await recovery

    await try_for_a_while()
    assert await runs.rows(OUTCOMES, id=UUID(run_id)) == [("s00000", 1, None, None)]
    await next_round(parts)
    await try_for_a_while()
    assert await runs.rows(OUTCOMES, id=UUID(run_id)) == [("s00000", 1, "lost", "lease_lost")]
    await parts.complete("s00000")
    assert await runs.finish(run_id) == "succeeded"


async def test_many_attempts_with_effects(runs: Runs, engine_settings: EngineSettings) -> None:
    """None is repeated, although the first one of them already lets the run fail."""
    handlers = replacing(lambda _: {"main": 1}, repeatable=False)
    parts = Parts(runs.database, engine_settings, handlers)
    run_id = await runs.submit(fan_out(12))
    await parts.orchestrator.start_next_run()
    await parts.complete("start")
    await Losses(runs, lease=0).lose(UUID(run_id), 10)
    assert await parts.orchestrator.end_next_lost_attempt()
    assert await runs.finish(run_id) == "failed"
    ends = [row[1:] for row in await runs.rows(OUTCOMES, id=UUID(run_id))]
    assert ends == [(1, "failed", "outcome_unknown")] * 10
    steps = await runs.steps(run_id)
    assert (steps["s00010"], steps["s00011"]) == (("cancelled", 0), ("cancelled", 0))
