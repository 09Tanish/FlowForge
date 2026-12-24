"""A worker that is told to stop finishes what it can, and always ends in time."""

import asyncio
import time
from collections import Counter

import pytest
from engines import Runs, chain, fan_out
from outages import Gate
from processes import Cluster, Member, eventually

STATE = "SELECT state, ended FROM workers WHERE name = 'worker'"


async def timed_stop(member: Member) -> float:
    begun = time.monotonic()
    assert await member.stop(20) == 0
    return time.monotonic() - begun


async def test_an_idle_worker_stops_at_once(cluster: Cluster, runs: Runs) -> None:
    await cluster.orchestrator()  # Without it there is no queue, and the worker isn't ready.
    worker = await cluster.worker("worker")
    await runs.wait(lambda: _is(runs, ("healthy", None)))
    assert await timed_stop(worker) < 2
    assert worker.last["shutdown"] == "graceful"
    assert await runs.rows(STATE) == [("offline", "stopped")]


async def _is(runs: Runs, expected: tuple[str, str | None]) -> bool:
    return await runs.rows(STATE) == [expected]


async def test_it_finishes_its_steps_and_takes_no_new_ones(cluster: Cluster, runs: Runs) -> None:
    await cluster.orchestrator()
    worker = await cluster.worker("worker", HANDLER_SECONDS="1.5", ENGINE_CONCURRENCY="2")
    run_id = await runs.submit(fan_out(10))
    await eventually(lambda: cluster.executions.total() == 2)
    worker.process.terminate()
    # The lease is shorter than the step, so it also has to be renewed meanwhile.
    await runs.wait(lambda: _is(runs, ("draining", None)), 1)
    assert await asyncio.wait_for(worker.process.wait(), 5) == 0
    assert cluster.executions.total() == 2
    assert worker.last["shutdown"] == "graceful"
    counted = (await runs.read(run_id))["step_counts"]
    assert counted == {"succeeded": 3, "ready": 8}
    await cluster.worker("next")
    assert await runs.finish(run_id) == "succeeded"
    ((repeated,),) = await runs.rows("SELECT count(*) FROM step_attempts WHERE attempt > 1")
    assert repeated == 0


async def test_steps_that_take_too_long_are_left_to_their_leases(
    cluster: Cluster, runs: Runs
) -> None:
    await cluster.orchestrator()
    # The lease is longer than stopping may take, so that the step is surely still as it was left.
    worker = await cluster.worker(
        "worker", "slow", ENGINE_SHUTDOWN_SECONDS="0.5", ENGINE_LEASE_SECONDS="5"
    )
    run_id = await runs.submit(chain(2))
    await runs.wait_for_step(run_id, "s00000", "running")
    assert await timed_stop(worker) < 3
    assert worker.last["shutdown"] == "steps_left"
    assert await runs.rows(STATE) == [("offline", "stopped")]
    assert (await runs.steps(run_id))["s00000"] == ("running", 1)
    await cluster.worker("next")
    assert await runs.finish(run_id) == "succeeded"
    query = "SELECT outcome FROM step_attempts WHERE node_id = 's00000' ORDER BY attempt"
    assert await runs.rows(query) == [("lost",), ("succeeded",)]


async def test_a_killed_worker_looks_different_from_a_stopped_one(
    cluster: Cluster, runs: Runs
) -> None:
    orchestrator = await cluster.orchestrator()
    worker = await cluster.worker("worker")
    await runs.wait(lambda: _is(runs, ("healthy", None)))
    await worker.kill()
    await runs.wait(lambda: _is(runs, ("offline", "silent")), 5)
    assert worker.said("Engine stopped") == 0
    await orchestrator.until("Worker silent")
    (entry,) = [entry for entry in orchestrator.entries if entry["message"] == "Worker silent"]
    assert (entry["level"], entry["worker_name"]) == ("WARNING", "worker")
    stopped = await cluster.worker("stopped")
    await stopped.stop()
    await asyncio.sleep(1)  # Longer than its last report would have been valid.
    assert orchestrator.said("Worker silent") == 1
    await orchestrator.stop()
    assert orchestrator.last["counts"]["worker_silent"] == 1


@pytest.mark.parametrize("handler", ["none", "hang"])
@pytest.mark.parametrize("missing", ["postgres", "redis", "both"])
@pytest.mark.parametrize("how", ["closed", "frozen"])
async def test_it_ends_in_time_during_an_outage(  # noqa: PLR0913 - three ways to make it hard
    cluster: Cluster,
    runs: Runs,
    postgres_gate: Gate,
    redis_gate: Gate,
    *,
    handler: str,
    missing: str,
    how: str,
) -> None:
    limits = {"DEPENDENCY_TIMEOUT_SECONDS": "0.5", "ENGINE_SHUTDOWN_SECONDS": "1"}
    await cluster.orchestrator(REDIS_PORT=str(redis_gate.target))
    worker = await cluster.worker(
        "worker",
        handler,
        POSTGRES_PORT=str(postgres_gate.port),
        REDIS_PORT=str(redis_gate.port),
        HANDLER_SECONDS="0.3",
        **limits,
    )
    run_id = await runs.submit(fan_out(20))
    await eventually(lambda: cluster.executions.total() >= 4)
    gates = {"postgres": [postgres_gate], "redis": [redis_gate]}
    for gate in gates.get(missing, [postgres_gate, redis_gate]):
        gate.close() if how == "closed" else gate.freeze()
    await asyncio.sleep(0.2)
    # One second for the steps, half a second each for the registry and for closing, and two
    # seconds that SQLAlchemy waits for connections that hang. The rest is for a busy machine.
    assert await timed_stop(worker) < 5.5
    for gate in (postgres_gate, redis_gate):
        gate.open()
    await cluster.worker("next", REDIS_PORT=str(redis_gate.target))
    assert await runs.finish(run_id) == "succeeded"


async def test_an_idle_worker_ends_in_time_when_postgresql_hangs(
    cluster: Cluster, runs: Runs, postgres_gate: Gate
) -> None:
    """It has open connections. So its goodbye doesn't fail, but hangs."""
    await cluster.orchestrator()
    worker = await cluster.worker(
        "worker",
        POSTGRES_PORT=str(postgres_gate.port),
        DEPENDENCY_TIMEOUT_SECONDS="0.5",
        ENGINE_HEARTBEAT_SECONDS="60",
    )
    assert await runs.finish(await runs.submit(fan_out(10))) == "succeeded"
    postgres_gate.freeze()
    assert await timed_stop(worker) < 3
    assert worker.last["shutdown"] == "graceful"


async def test_results_that_cannot_be_saved_do_not_delay_the_end(
    cluster: Cluster, runs: Runs, postgres_gate: Gate
) -> None:
    """As by default, the lease is longer than the time to stop. So it still tries to save them."""
    await cluster.orchestrator()
    worker = await cluster.worker(
        "worker",
        POSTGRES_PORT=str(postgres_gate.port),
        DEPENDENCY_TIMEOUT_SECONDS="0.5",
        ENGINE_LEASE_SECONDS="60",
        ENGINE_SHUTDOWN_SECONDS="1",
        HANDLER_SECONDS="0.3",
    )
    run_id = await runs.submit(fan_out(20))
    await eventually(lambda: cluster.executions.total() >= 4)
    postgres_gate.freeze()
    # Waiting until the connections have ended would take two more seconds.
    assert await timed_stop(worker) < 3
    assert worker.last["shutdown"] == "steps_left"
    await runs.rows("UPDATE step_attempts SET lease_expires_at = now() WHERE outcome IS NULL")
    await cluster.worker("next")
    assert await runs.finish(run_id) == "succeeded"


async def test_an_orchestrator_stops_in_time_during_an_outage(
    cluster: Cluster, runs: Runs, postgres_gate: Gate
) -> None:
    orchestrator = await cluster.orchestrator(
        POSTGRES_PORT=str(postgres_gate.port), DEPENDENCY_TIMEOUT_SECONDS="0.5"
    )
    await orchestrator.until("Became the active orchestrator")
    run_id = await runs.submit(chain(1))
    postgres_gate.freeze()
    # A pass in progress could take ten seconds, and is cut off after half a second.
    assert await timed_stop(orchestrator) < 5
    postgres_gate.open()
    await cluster.orchestrator("next")
    await cluster.worker("worker")
    assert await runs.finish(run_id) == "succeeded"


async def test_stopping_workers_one_after_another(cluster: Cluster, runs: Runs) -> None:
    """As an update does it: every worker is replaced, and no attempt is lost."""
    await cluster.orchestrator()
    old = await cluster.workers(3, HANDLER_SECONDS="0.05")
    run_ids = [await runs.submit(chain(40)) for _ in range(3)]
    for number, worker in enumerate(old):
        await cluster.worker(f"new-{number}", HANDLER_SECONDS="0.05")
        assert await worker.stop() == 0
        assert worker.last["shutdown"] == "graceful"
    for run_id in run_ids:
        assert await runs.finish(run_id) == "succeeded"
    counted = Counter(await runs.rows("SELECT outcome FROM step_attempts"))
    assert counted == {("succeeded",): 123}
