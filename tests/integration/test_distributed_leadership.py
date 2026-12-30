"""One orchestrator is active at a time, and another one takes over whatever happens to it."""

import asyncio
import time
from collections import Counter
from contextlib import suppress

import pytest
from engines import Parts, Runs, chain, fan_out, running
from outages import Gate, OwnRedis
from processes import Cluster, Member, eventually
from redis.exceptions import ResponseError

from flowforge_engine.config import EngineSettings
from flowforge_engine.leadership import Leadership, Term

SUCCEEDED = "SELECT count(*) FROM steps WHERE state = 'succeeded'"
ACTIVE = "Became the active orchestrator"
OVER = "No longer the active orchestrator"
SESSIONS = "SELECT count(*) FROM pg_stat_activity WHERE application_name = 'flowforge-leadership'"
HOLDERS = """
    SELECT count(*) FROM pg_locks JOIN pg_database d ON d.oid = pg_locks.database
    WHERE locktype = 'advisory' AND granted AND d.datname = current_database()
"""


async def number(runs: Runs, query: str) -> int:
    ((found,),) = await runs.rows(query)
    return int(found)


async def finish_all(runs: Runs, run_ids: list[str]) -> None:
    for run_id in run_ids:
        assert await runs.finish(run_id) == "succeeded"
    assert await number(runs, "SELECT count(*) FROM step_attempts WHERE attempt > 1") == 0


async def find_active(members: list[Member]) -> Member:
    """The one that became active and hasn't stopped being it."""

    def active() -> list[Member]:
        return [
            m for m in members if m.process.returncode is None and m.said(ACTIVE) > m.said(OVER)
        ]

    await eventually(lambda: len(active()) == 1)
    return active()[0]


class Candidate:
    """One process that wants to be active, without anything to do once it is."""

    def __init__(self, settings: EngineSettings) -> None:
        self.stopping = asyncio.Event()
        self.terms: list[Term] = []
        self.leadership = Leadership(settings, self.stopping, self._lead)
        self.errors: Counter[str] = Counter()
        self._task = asyncio.create_task(self._run())

    @property
    def is_active(self) -> bool:
        return bool(self.terms) and self.terms[-1].check()

    async def _lead(self, term: Term) -> None:
        self.terms.append(term)
        await term.over.wait()

    async def _run(self) -> None:
        while not self.stopping.is_set():
            try:
                if not await self.leadership.work():
                    await asyncio.sleep(0.05)
            except OSError as error:
                self.errors[type(error).__name__] += 1
                await asyncio.sleep(0.05)

    async def stop(self) -> None:
        self.stopping.set()
        await self._task
        await self.leadership.close()


async def test_two_orchestrators_that_start_together(cluster: Cluster, runs: Runs) -> None:
    run_ids = [await runs.submit(fan_out(20)) for _ in range(3)]
    members = list(await asyncio.gather(*(cluster.orchestrator(f"o{i}") for i in range(2))))
    active = await find_active(members)
    await cluster.worker("worker")
    await finish_all(runs, run_ids)
    (standby,) = [member for member in members if member is not active]
    assert standby.said(ACTIVE) == 0
    assert await number(runs, HOLDERS) == 1
    assert [await member.stop() for member in members] == [0, 0]
    assert active.last["counts"]["message_sent.first"] == 63  # Each step once.
    assert "message_sent.first" not in standby.last["counts"]


@pytest.mark.parametrize("ending", ["kill", "stop"])
async def test_another_one_takes_over(cluster: Cluster, runs: Runs, ending: str) -> None:
    run_id = await runs.submit(chain(60))
    members = list(await asyncio.gather(*(cluster.orchestrator(f"o{i}") for i in range(2))))
    active = await find_active(members)
    await cluster.worker("worker")
    await runs.wait_for_step(run_id, "s00010", "succeeded")
    await (active.kill() if ending == "kill" else active.stop())
    ended = time.monotonic()
    (other,) = [member for member in members if member is not active]
    await other.until(ACTIVE)
    # PostgreSQL notices the end of the connection at once, and nobody has to wait for a time limit.
    assert time.monotonic() - ended < 0.9
    await finish_all(runs, [run_id])


async def test_leading_many_times_leaves_no_connections(
    engine_settings: EngineSettings, runs: Runs
) -> None:
    for _ in range(20):
        candidate = Candidate(engine_settings)
        await runs.wait(lambda one=candidate: asyncio.sleep(0, one.is_active))  # type: ignore[misc]
        assert await number(runs, HOLDERS) == 1
        await candidate.stop()
    await runs.wait(lambda: _is(runs, SESSIONS, 0))
    assert await number(runs, HOLDERS) == 0


async def _is(runs: Runs, query: str, expected: int) -> bool:
    return await number(runs, query) == expected


async def test_the_connection_is_ended_by_postgresql(
    engine_settings: EngineSettings, runs: Runs
) -> None:
    """Such as by a restart, or by an administrator. The process notices it at once."""
    patient = engine_settings.model_copy(update={"engine_leader_seconds": 6})
    candidate = Candidate(patient)
    await runs.wait(lambda: asyncio.sleep(0, candidate.is_active))
    ended = "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE application_name = 'flowforge-leadership'"  # noqa: E501
    await runs.rows(ended)
    async with asyncio.timeout(1):  # The next regular check is after two seconds.
        await candidate.terms[0].over.wait()
    await runs.wait(lambda: asyncio.sleep(0, len(candidate.terms) == 2 and candidate.is_active))
    assert await number(runs, HOLDERS) == 1
    await candidate.stop()


async def test_nobody_leads_twice_when_the_network_is_gone(
    engine_settings: EngineSettings, runs: Runs, postgres_gate: Gate
) -> None:
    """Neither side sees the end of the connection. The process gives up before PostgreSQL does."""
    cut_off = Candidate(engine_settings.model_copy(update={"postgres_port": postgres_gate.port}))
    await runs.wait(lambda: asyncio.sleep(0, cut_off.is_active))
    other = Candidate(engine_settings)
    await asyncio.sleep(0.5)
    assert not other.is_active
    frozen_at = time.monotonic()
    postgres_gate.freeze()
    while not other.is_active:
        assert time.monotonic() - frozen_at < 5
        await asyncio.sleep(0.005)
    assert not cut_off.is_active
    taken_after = time.monotonic() - frozen_at
    # Not at once, because it might only have been a delay. And not much later than allowed.
    assert 0.5 < taken_after < 2.5
    postgres_gate.open()
    await asyncio.sleep(0.5)
    assert not cut_off.is_active
    assert other.is_active
    assert await number(runs, HOLDERS) == 1
    await asyncio.gather(cut_off.stop(), other.stop())


async def test_a_short_interruption_changes_nothing(
    engine_settings: EngineSettings, runs: Runs, postgres_gate: Gate
) -> None:
    patient = engine_settings.model_copy(
        update={"postgres_port": postgres_gate.port, "engine_leader_seconds": 6}
    )
    candidate = Candidate(patient)
    await runs.wait(lambda: asyncio.sleep(0, candidate.is_active))
    postgres_gate.freeze()
    await asyncio.sleep(1)
    postgres_gate.open()
    await asyncio.sleep(2.5)  # The next check has succeeded by then.
    assert len(candidate.terms) == 1
    assert candidate.is_active
    await candidate.stop()


async def test_a_frozen_orchestrator_returns_after_another_one_took_over(
    cluster: Cluster, runs: Runs
) -> None:
    """Its connection is gone and its clock went on, so it knows that its time is over."""
    run_id = await runs.submit(chain(150))
    frozen = await cluster.orchestrator("frozen")
    await frozen.until(ACTIVE)
    await cluster.worker("worker")
    other = await cluster.orchestrator("other")
    await runs.wait_for_step(run_id, "s00005", "succeeded")
    frozen.freeze()
    await other.until(ACTIVE)
    await runs.wait_for_step(run_id, "s00030", "succeeded")
    frozen.thaw()
    await frozen.until(OVER)
    await finish_all(runs, [run_id])
    assert await number(runs, HOLDERS) == 1
    assert frozen.said(ACTIVE) == 1
    assert other.said(OVER) == 0


async def test_leadership_does_not_need_redis(
    gated_settings: EngineSettings, runs: Runs, redis_gate: Gate
) -> None:
    redis_gate.close()
    first, second = Candidate(gated_settings), Candidate(gated_settings)
    await runs.wait(lambda: asyncio.sleep(0, first.is_active or second.is_active))
    assert first.is_active != second.is_active
    active, waiting = (first, second) if first.is_active else (second, first)
    await active.stop()
    await runs.wait(lambda: asyncio.sleep(0, waiting.is_active))
    await waiting.stop()


async def test_redis_restarts_while_steps_are_sent(
    gated_settings: EngineSettings, runs: Runs, own_redis: OwnRedis
) -> None:
    """It loses everything. The same orchestrator stays active, and sends again what is missing."""
    run_ids = [await runs.submit(fan_out(100)) for _ in range(3)]
    async with running(gated_settings):
        await runs.wait_for_step(run_ids[0], "s00020", "succeeded")
        await asyncio.to_thread(own_redis.stop)
        await asyncio.sleep(0.5)
        assert await number(runs, HOLDERS) == 1
        await asyncio.to_thread(own_redis.start)
        await finish_all(runs, run_ids)
        assert await number(runs, HOLDERS) == 1


async def test_redis_is_full_for_a_while(
    gated_settings: EngineSettings, runs: Runs, own_redis: OwnRedis
) -> None:
    """Nothing can be sent, but nothing is lost, and no process ends."""
    run_ids = [await runs.submit(fan_out(100)) for _ in range(3)]
    async with running(gated_settings):
        await runs.wait_for_step(run_ids[0], "s00020", "succeeded")
        await own_redis.client.config_set("maxmemory", 1)
        try:
            with pytest.raises(ResponseError, match="maxmemory"):
                await own_redis.client.set("one", "more")
            before = -1
            while before != (now := await number(runs, SUCCEEDED)):  # What was sent already.
                before = now
                await asyncio.sleep(1)
            assert before < 303
            assert await number(runs, HOLDERS) == 1
        finally:
            await own_redis.client.config_set("maxmemory", 0)
        await finish_all(runs, run_ids)


async def test_two_active_dispatchers_only_waste_messages(
    engine_settings: EngineSettings, runs: Runs, cluster: Cluster
) -> None:
    """As if the leadership had failed completely. No step is executed twice."""
    run_ids = [await runs.submit(fan_out(30)) for _ in range(4)]
    await cluster.workers(2)
    pairs = [Parts(runs.database, engine_settings) for _ in range(2)]

    async def lead(parts: Parts) -> None:
        while True:
            await asyncio.gather(parts.orchestrator.work(), parts.dispatcher.work())
            await asyncio.sleep(0.005)

    leading = [asyncio.create_task(lead(parts)) for parts in pairs]
    await finish_all(runs, run_ids)
    for task in leading:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
    sent = [parts.storage.monitor.counts["message_sent", "first"] for parts in pairs]  # type: ignore[index]
    assert min(sent) > 0
    assert sum(cluster.executions.values()) == 120
    for parts in pairs:
        await parts.close()


async def test_a_proxy_that_swaps_the_connection_ends_the_term(
    engine_settings: EngineSettings, runs: Runs
) -> None:
    """The check asks for the lock itself. An answer alone wouldn't prove anything."""
    candidate = Candidate(engine_settings)
    await runs.wait(lambda: asyncio.sleep(0, candidate.is_active))
    connection = candidate.leadership._connection
    assert connection
    await connection.ask("SELECT pg_advisory_unlock_all()", seconds=1)
    async with asyncio.timeout(1):
        await candidate.terms[0].over.wait()
    await candidate.stop()
