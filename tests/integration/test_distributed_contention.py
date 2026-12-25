"""Lost attempts in runs that are always in use, with processes of their own: F-24.

test_engine_contention.py shows the same step by step. Here real workers compete for the lock on a
run, and an orchestrator with the usual pause of the product has to get it in time.
"""

import asyncio
import signal
from uuid import UUID

import pytest
from engines import Parts, Runs, chain, expire, fan_out
from losses import Losses
from outages import Gate
from processes import Cluster, eventually
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from flowforge_engine.config import EngineSettings
from flowforge_shared.database import create_engine

pytestmark = pytest.mark.usefixtures("nothing_remains")

ENGINE = "flowforge-orchestrator"  # What its connections are called.
USUAL = {"ENGINE_POLL_SECONDS": "0.5"}
# The target, with a run that is always in use. Without the correction it was more than 30 seconds.
SECONDS = 5
LOST = """
    SELECT run_id, node_id, finished_at IS NOT NULL,
        extract(epoch FROM coalesce(finished_at, clock_timestamp()) - lease_expires_at)::float,
        outcome
    FROM step_attempts WHERE lease_owner = :owner
"""
REPEATED = """
    SELECT count(*) FROM step_attempts lost JOIN step_attempts next USING (run_id, node_id)
    WHERE lost.lease_owner = :owner AND next.attempt = lost.attempt + 1
        AND next.outcome = 'succeeded'
"""
ACCEPTED = """
    SELECT max(times) FROM (
        SELECT count(*) AS times FROM step_attempts WHERE outcome = 'succeeded'
        GROUP BY run_id, node_id
    ) AS steps
"""
ACTIVE = "Became the active orchestrator"
END_LEADERSHIP = """
    SELECT pg_terminate_backend(pid) FROM pg_stat_activity
    WHERE application_name = 'flowforge-leadership'
"""
WAITING = f"""
    SELECT count(*) FROM pg_stat_activity
    WHERE application_name = '{ENGINE}' AND wait_event_type = 'Lock'
"""  # noqa: S608 - a constant


async def is_waiting(runs: Runs) -> bool:
    return await runs.rows(WAITING) == [(1,)]


async def check_in_time(runs: Runs, losses: Losses) -> None:
    """Wait until each loss was noticed and repeated. None may take too long, or come too early."""

    async def all_repeated() -> bool:
        found = await runs.rows(LOST, owner=losses.owner)
        slow = {node: round(late, 1) for _, node, _, late, _ in found if late > SECONDS}
        assert not slow, f"seconds after the end of the lease: {slow}"
        return await runs.rows(REPEATED, owner=losses.owner) == [(losses.number,)]

    await runs.wait(all_repeated, 60)
    found = await runs.rows(LOST, owner=losses.owner)
    assert len(found) == losses.number
    for _, _, has_ended, late, outcome in found:
        assert (has_ended, outcome) == (True, "lost")
        assert late >= 0


async def check_busy(runs: Runs, run_id: str) -> None:
    """The run never calmed down, which would have made it easy."""
    waiting = "SELECT count(*) FROM steps WHERE run_id = :id AND state = 'ready'"
    assert (await runs.rows(waiting, id=UUID(run_id)))[0][0] > 100


@pytest.mark.parametrize("workers", [1, 2, 4, 8])
async def test_one_large_run_that_is_always_in_use(
    cluster: Cluster, runs: Runs, workers: int
) -> None:
    run_id = await runs.submit(fan_out(4000))
    await cluster.orchestrator(**USUAL)
    await cluster.workers(workers)
    await eventually(lambda: cluster.executions.total() >= 20, 60)
    losses = Losses(runs, lease=0.2)
    for number in (1, 1, 1, 5, 1, 1):  # One at a time, and several at once.
        assert await losses.lose(UUID(run_id), number) == number
        await asyncio.sleep(0.3)
    await check_in_time(runs, losses)
    await check_busy(runs, run_id)
    # In the middle of all that, with other attempts that are lost right now.
    await losses.lose(UUID(run_id), 5)
    assert (await runs.api.post(f"/runs/{run_id}/cancel")).status_code == 200
    assert await runs.finish(run_id) == "cancelled"
    assert await runs.rows(ACCEPTED) == [(1,)]


async def test_small_runs_beside_a_large_one(cluster: Cluster, runs: Runs) -> None:
    large = await runs.submit(fan_out(3000))
    await cluster.orchestrator(**USUAL)
    await cluster.workers(4)
    await eventually(lambda: cluster.executions.total() >= 20, 60)
    small = [await runs.submit(fan_out(40)) for _ in range(6)]
    losses = Losses(runs, lease=0.2)
    for run_id in small:
        await runs.wait_for_step(run_id, "start", "succeeded")
        assert await losses.lose(UUID(run_id)) == 1
        assert await losses.lose(UUID(large)) == 1
    await check_in_time(runs, losses)
    for run_id in small:
        assert await runs.finish(run_id) == "succeeded"
    await check_busy(runs, large)
    assert (await runs.api.post(f"/runs/{large}/cancel")).status_code == 200
    assert await runs.finish(large) == "cancelled"


async def test_long_steps_in_a_busy_run_are_left_alone(cluster: Cluster, runs: Runs) -> None:
    """They take twice as long as their lease, which their worker renews all the time."""
    run_id = await runs.submit(fan_out(2000))
    await cluster.orchestrator(**USUAL)
    slow = {"HANDLER_SECONDS": "6", "ENGINE_LEASE_SECONDS": "3"}
    await cluster.worker("slow", **slow)
    await eventually(lambda: cluster.executions["slow"] == 4, 60)
    await cluster.workers(3)
    losses = Losses(runs, lease=0.2)
    for _ in range(5):
        await losses.lose(UUID(run_id))
        await asyncio.sleep(0.3)
    await check_in_time(runs, losses)
    await eventually(lambda: cluster.executions["slow"] >= 8, 30)
    ends = """
        SELECT outcome, count(*) FROM step_attempts a JOIN workers w ON w.id = a.lease_owner
        WHERE w.name = 'slow' AND node_id <> 'start' GROUP BY 1
    """
    ended = dict(await runs.rows(ends))
    assert ended["succeeded"] >= 4
    assert "lost" not in ended
    assert (await runs.api.post(f"/runs/{run_id}/cancel")).status_code == 200


@pytest.mark.parametrize("what", ["killed", "frozen", "stopped", "without its leadership"])
async def test_the_orchestrator_ends_while_its_recovery_waits(
    cluster: Cluster, runs: Runs, what: str
) -> None:
    """The next one finds the attempt again, because nothing but PostgreSQL knows about it."""
    first = await cluster.orchestrator("first", DATABASE_TIMEOUT_SECONDS="4")
    await first.until("Unfinished runs checked")
    second = await cluster.orchestrator("second", DATABASE_TIMEOUT_SECONDS="4")
    run_id = await runs.submit(chain(2), {"kept": True})
    victim = await cluster.worker("victim", "before result", "start")
    assert await asyncio.wait_for(victim.process.wait(), 20) == -signal.SIGKILL
    async with runs.database.begin() as connection:
        await connection.execute(text("SELECT 1 FROM runs FOR UPDATE"))
        await runs.wait(lambda: is_waiting(runs), 9)
        if what == "killed":
            await first.kill()
        elif what == "frozen":
            first.freeze()
        elif what == "stopped":
            assert await first.stop(6) == 0
        else:
            await runs.rows(END_LEADERSHIP)
    await cluster.worker("other")
    assert await runs.finish(run_id) == "succeeded"
    if what != "without its leadership":  # Otherwise the first one may get it again.
        assert second.said(ACTIVE) == 1
    if what == "frozen":
        first.thaw()  # What it still had in mind has no effect any more.
        await first.until("No longer the active orchestrator")
    ends = "SELECT attempt, outcome FROM step_attempts WHERE node_id = 'start' ORDER BY attempt"
    assert await runs.rows(ends) == [(1, "lost"), (2, "succeeded")]


@pytest.mark.parametrize("how", ["closed", "frozen"])
async def test_postgres_goes_away_while_the_recovery_waits(
    runs: Runs, gated_settings: EngineSettings, postgres_gate: Gate, how: str
) -> None:
    """Its transaction ends too, although PostgreSQL may not even know that nobody is there."""
    settings = gated_settings.model_copy(update={"database_timeout_seconds": 4})
    database = create_engine(settings, ENGINE)
    direct, gated = Parts(runs.database, settings), Parts(database, settings)
    run_id = await runs.submit(chain(1))
    await direct.orchestrator.start_next_run()
    await direct.complete("start")
    await direct.claim()
    await expire(runs)
    async with runs.database.begin() as connection:
        await connection.execute(text("SELECT 1 FROM runs FOR UPDATE"))
        recovery = asyncio.create_task(gated.orchestrator.end_next_lost_attempt())
        await runs.wait(lambda: is_waiting(runs), 9)
        if how == "closed":
            postgres_gate.close()
        else:
            postgres_gate.freeze()
        with pytest.raises((OSError, DBAPIError)):
            await recovery

    async def nothing_is_left() -> bool:
        idle = f"SELECT count(*) FROM pg_stat_activity WHERE application_name = '{ENGINE}'"  # noqa: S608
        return await runs.rows(f"{idle} AND state <> 'idle'") == [(0,)]

    await runs.wait(nothing_is_left, 9)
    unchanged = "SELECT outcome FROM step_attempts WHERE node_id = 's00000'"
    assert await runs.rows(unchanged) == [(None,)]
    postgres_gate.open()
    assert await gated.orchestrator.end_next_lost_attempt()
    await direct.complete("s00000")
    assert await runs.finish(run_id) == "succeeded"
    await database.dispose()
