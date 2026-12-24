"""Workers and orchestrators that disappear, as processes of their own: decision 0008 still holds.

`Runs.finish` checks after every run that the events, the attempts and the saved state agree, that
each step has at most one accepted result, and that nothing started before what it depends on.
"""

import asyncio
import signal
from collections import Counter
from uuid import UUID

import pytest
from engines import Runs, chain, fan_out
from outages import Gate, OwnRedis
from processes import Cluster, eventually

ACTIVE = "Became the active orchestrator"


async def outcomes(runs: Runs, run_id: str) -> Counter[str | None]:
    query = "SELECT outcome FROM step_attempts WHERE run_id = :id"
    return Counter(outcome for (outcome,) in await runs.rows(query, id=UUID(run_id)))


async def results(runs: Runs) -> dict[tuple[object, ...], tuple[object, ...]]:
    """Every accepted result, with the attempt and the time that belong to it."""
    query = """
        SELECT o.run_id, o.node_id, port, data::text, attempt, finished_at
        FROM step_outputs o JOIN step_attempts a USING (run_id, node_id) WHERE outcome = 'succeeded'
    """
    return {row[:3]: row[3:] for row in await runs.rows(query)}


@pytest.mark.parametrize(
    ("point", "executions", "lost"),
    [
        ("before claim", 0, 0),
        ("before acknowledging", 0, 1),
        ("after claim", 0, 1),
        ("during execution", 1, 1),
        ("before result", 1, 1),
        ("after result", 1, 0),
    ],
)
async def test_another_worker_continues(
    cluster: Cluster, runs: Runs, point: str, executions: int, lost: int
) -> None:
    await cluster.orchestrator()
    run_id = await runs.submit(chain(4), {"kept": True})
    # For "during execution", the first node that passes through ends the process.
    target = "s00000" if point == "during execution" else "s00001"
    victim = await cluster.worker("victim", point, target)
    assert await asyncio.wait_for(victim.process.wait(), 20) == -signal.SIGKILL
    # One execution of s00000 comes before the crash at s00001.
    assert cluster.executions["victim"] == executions + (point != "during execution")
    before = await results(runs)
    await cluster.worker("other")
    assert await runs.finish(run_id) == "succeeded"
    assert before.items() <= (await results(runs)).items()  # Nothing accepted was replaced.
    assert await outcomes(runs, run_id) == Counter({"succeeded": 5, "lost": lost})
    assert (await runs.outputs(run_id))["s00003"] == {"kept": True}


async def test_a_step_with_effects_is_not_repeated_by_another_worker(
    cluster: Cluster, runs: Runs
) -> None:
    await cluster.orchestrator(NOT_REPEATABLE="yes")
    run_id = await runs.submit(chain(2))
    victim = await cluster.worker("victim", "during execution", NOT_REPEATABLE="yes")
    await victim.process.wait()
    await cluster.worker("other", NOT_REPEATABLE="yes")
    assert await runs.finish(run_id) == "failed"
    step = await runs.step(run_id, "s00000")
    assert step["last_attempt"]["error"]["code"] == "outcome_unknown"
    assert cluster.executions == {"victim": 1}


async def test_an_orchestrator_that_does_not_know_the_node_does_not_repeat_it(
    cluster: Cluster, runs: Runs
) -> None:
    """Nobody can tell whether repeating is harmless. In Phase 2A this counted as harmless."""
    await cluster.orchestrator(WITHOUT_PASS_THROUGH="yes")
    run_id = await runs.submit(chain(2))
    victim = await cluster.worker("victim", "during execution")
    await victim.process.wait()
    await cluster.worker("other")
    assert await runs.finish(run_id) == "failed"
    step = await runs.step(run_id, "s00000")
    assert step["last_attempt"]["error"]["code"] == "outcome_unknown"
    assert cluster.executions == {"victim": 1}


async def test_several_workers_end_together(cluster: Cluster, runs: Runs) -> None:
    await cluster.orchestrator()
    workers = await cluster.workers(4, HANDLER_SECONDS="0.2", ENGINE_CONCURRENCY="2")
    run_ids = [await runs.submit(fan_out(30)) for _ in range(3)]
    await eventually(lambda: cluster.executions.total() >= 20)
    before = await results(runs)
    await asyncio.gather(*(worker.kill() for worker in workers[:3]))
    lost = 0
    for run_id in run_ids:
        assert await runs.finish(run_id, 60) == "succeeded"
        counted = await outcomes(runs, run_id)
        assert counted["succeeded"] == 31
        lost += counted["lost"]
    assert 1 <= lost <= 6  # Three workers with two places each.
    assert before.items() <= (await results(runs)).items()


async def test_all_workers_disappear_and_later_others_come(cluster: Cluster, runs: Runs) -> None:
    orchestrator = await cluster.orchestrator()
    workers = await cluster.workers(3, HANDLER_SECONDS="0.1")
    run_ids = [await runs.submit(fan_out(25)), await runs.submit(chain(25))]
    await eventually(lambda: cluster.executions.total() >= 15)
    await asyncio.gather(*(worker.kill() for worker in workers))
    before = await results(runs)
    await orchestrator.until("Attempt lost")
    await asyncio.sleep(2)  # Longer than a lease, and than every interval.
    assert (await results(runs)) == before
    states = {(await runs.read(run_id))["state"] for run_id in run_ids}
    assert states == {"running"}
    ((open_attempts,),) = await runs.rows(
        "SELECT count(*) FROM step_attempts WHERE outcome IS NULL"
    )
    assert open_attempts == 0  # They wait as ready steps, and not as attempts of nobody.
    await cluster.worker("late")
    for run_id in run_ids:
        assert await runs.finish(run_id) == "succeeded"
    assert before.items() <= (await results(runs)).items()


async def test_the_orchestrator_restarts_while_workers_continue(
    cluster: Cluster, runs: Runs
) -> None:
    orchestrator = await cluster.orchestrator()
    await cluster.workers(2, HANDLER_SECONDS="0.1", ENGINE_CONCURRENCY="2")
    run_ids = [await runs.submit(fan_out(60)), await runs.submit(chain(10))]
    await eventually(lambda: cluster.executions.total() >= 10)
    await orchestrator.kill()
    at_the_end = cluster.executions.total()
    # The workers still have messages, and need nobody to execute them.
    await eventually(lambda: cluster.executions.total() >= at_the_end + 5)
    again = await cluster.orchestrator("again")
    await again.until(ACTIVE)
    for run_id in run_ids:
        assert await runs.finish(run_id) == "succeeded"
        assert (await outcomes(runs, run_id)).keys() == {"succeeded"}
    assert cluster.executions.total() == 70


async def test_a_worker_loses_postgresql_for_a_moment(
    cluster: Cluster, runs: Runs, postgres_gate: Gate
) -> None:
    """Shorter than the lease: the result waits in the worker, and is saved."""
    await cluster.orchestrator()
    worker = await cluster.worker(
        "cut-off",
        POSTGRES_PORT=str(postgres_gate.port),
        HANDLER_SECONDS="0.5",
        ENGINE_LEASE_SECONDS="6",
    )
    run_id = await runs.submit(chain(2))
    await runs.wait_for_step(run_id, "s00000", "running")
    postgres_gate.close()
    await asyncio.sleep(1.5)
    assert (await runs.steps(run_id))["s00000"] == ("running", 1)
    postgres_gate.open()
    assert await runs.finish(run_id) == "succeeded"
    assert await outcomes(runs, run_id) == {"succeeded": 3}
    assert cluster.executions == {"cut-off": 2}
    assert await worker.stop() == 0


async def test_a_worker_loses_postgresql_for_too_long(
    cluster: Cluster, runs: Runs, postgres_gate: Gate
) -> None:
    """Another worker repeats the step, and what the first one has computed is given up."""
    await cluster.orchestrator()
    cut_off = await cluster.worker(
        "cut-off", POSTGRES_PORT=str(postgres_gate.port), HANDLER_SECONDS="0.5"
    )
    run_id = await runs.submit(chain(2))
    await runs.wait_for_step(run_id, "s00000", "running")
    postgres_gate.close()
    await cluster.worker("other")
    assert await runs.finish(run_id) == "succeeded"
    before = await results(runs)
    await cut_off.until("Result given up, because the lease is over")
    postgres_gate.open()
    await cut_off.until("Working again")
    next_id = await runs.submit(fan_out(20))
    assert await runs.finish(next_id) == "succeeded"
    assert await outcomes(runs, run_id) == {"succeeded": 3, "lost": 1}
    assert before.items() <= (await results(runs)).items()
    assert cluster.executions["cut-off"] > 1  # It works again, for the next run.


async def test_one_worker_loses_redis(
    cluster: Cluster, runs: Runs, redis_gate: Gate, own_redis: OwnRedis
) -> None:
    """It finishes and saves what it has claimed. Meanwhile the others do the rest."""
    shared = {"REDIS_PORT": str(own_redis.port)}
    await cluster.orchestrator(**shared)
    cut_off = await cluster.worker(
        "cut-off", REDIS_PORT=str(redis_gate.port), HANDLER_SECONDS="0.4", ENGINE_CONCURRENCY="2"
    )
    run_id = await runs.submit(fan_out(30))
    await runs.wait_for_step(run_id, "start", "succeeded")
    await eventually(lambda: cluster.executions["cut-off"] >= 2)
    redis_gate.close()
    at_the_start = cluster.executions["cut-off"]
    await cluster.worker("other", HANDLER_SECONDS="0.1", **shared)
    assert await runs.finish(run_id) == "succeeded"
    assert await outcomes(runs, run_id) == {"succeeded": 31}  # Nothing was lost or repeated.
    assert cluster.executions["cut-off"] <= at_the_start + 2
    redis_gate.open()
    await cut_off.until("Working again")
    done = cluster.executions["cut-off"]
    assert await runs.finish(await runs.submit(fan_out(20))) == "succeeded"
    assert cluster.executions["cut-off"] > done


@pytest.mark.parametrize(
    ("role", "point", "lost"),
    [
        ("orchestrator", "while recording", 0),
        ("worker", "before claim", 0),
        ("worker", "before result", 1),
    ],
)
async def test_a_process_that_freezes_with_locks_does_not_stop_the_others(
    cluster: Cluster, runs: Runs, role: str, point: str, lost: int
) -> None:
    """It can't end its transaction any more, and neither can one without a network.

    Without a limit in PostgreSQL, the run would stay locked for as long as the connection exists.
    """
    settings = {"FREEZE": "once", "DATABASE_TIMEOUT_SECONDS": "1"}
    if role == "worker":
        await cluster.orchestrator()
        frozen = await cluster.worker("frozen", point, "s00001", **settings)
    else:
        frozen = await cluster.orchestrator("frozen", point, **settings)
    run_id = await runs.submit(chain(3))
    await eventually(lambda: frozen.is_frozen)
    holding = """
        SELECT application_name FROM pg_stat_activity
        WHERE state = 'idle in transaction' AND backend_xid IS NOT NULL
    """
    assert await runs.rows(holding) == [(f"flowforge-{role}",)]
    other = await cluster.worker("worker")
    if role == "orchestrator":
        other = await cluster.orchestrator("other")
    assert await runs.finish(run_id) == "succeeded"
    assert await outcomes(runs, run_id) == Counter({"succeeded": 4, "lost": lost})
    # When it continues, it changes nothing about this run, and it can do the next one alone.
    before = await results(runs)
    frozen.thaw()
    assert await other.stop() == 0
    assert await runs.finish(await runs.submit(chain(1))) == "succeeded"
    assert before.items() <= (await results(runs)).items()
    assert await outcomes(runs, run_id) == Counter({"succeeded": 4, "lost": lost})


async def test_a_worker_that_does_not_report_keeps_its_step(cluster: Cluster, runs: Runs) -> None:
    """Only the lease counts. Everybody believes that this worker is gone, and it isn't."""
    orchestrator = await cluster.orchestrator()
    await cluster.worker("quiet", HANDLER_SECONDS="2", ENGINE_HEARTBEAT_SECONDS="60")
    run_id = await runs.submit(chain(1))
    await runs.wait_for_step(run_id, "s00000", "running")
    await runs.rows("UPDATE workers SET expires_at = now() - interval '1 h' WHERE name = 'quiet'")
    await orchestrator.until("Worker silent")
    await cluster.worker("other")
    assert (await runs.steps(run_id))["s00000"] == ("running", 1)
    assert await runs.finish(run_id) == "succeeded"
    assert await outcomes(runs, run_id) == {"succeeded": 2}
    assert cluster.executions == {"quiet": 1}
    assert await runs.rows("SELECT state, ended FROM workers WHERE name = 'quiet'") == [
        ("offline", "silent")
    ]


async def test_everything_ends_at_the_same_time(cluster: Cluster, runs: Runs) -> None:
    members = [await cluster.orchestrator(), *(await cluster.workers(2, HANDLER_SECONDS="0.1"))]
    run_ids = [await runs.submit(chain(12)), await runs.submit(fan_out(30))]
    cancelled = await runs.submit(fan_out(40))
    await eventually(lambda: cluster.executions.total() >= 12)
    assert (await runs.api.post(f"/runs/{cancelled}/cancel")).status_code == 200
    await asyncio.gather(*(member.kill() for member in members))
    before = await results(runs)
    await cluster.orchestrator("next")
    await cluster.worker("next-worker")
    for run_id in run_ids:
        assert await runs.finish(run_id) == "succeeded"
    assert await runs.finish(cancelled) == "cancelled"  # It doesn't start again.
    assert before.items() <= (await results(runs)).items()
