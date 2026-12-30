"""What the orchestrator measures, and that only the active one says how much there is."""

import asyncio
import socket
import time
import urllib.request
from collections.abc import AsyncIterator
from contextlib import suppress
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from engines import Parts, Runs, chain, expire, fan_out, play, queued, running, using, workflow
from nodes import Outside, call
from processes import Cluster, Member
from prometheus_client.parser import text_string_to_metric_families
from sqlalchemy import text

from flowforge_engine import snapshot
from flowforge_engine.config import EngineSettings
from flowforge_engine.handlers import BUILTIN_HANDLERS
from flowforge_engine.leadership import Term
from flowforge_engine.registry import Registration
from flowforge_engine.snapshot import showing_state
from flowforge_shared import metrics
from flowforge_shared.metric_catalogue import CATALOGUE, TABLES

LEADER = "flowforge_leader"
AGE = "flowforge_snapshot_age_seconds"
OF_THE_ACTIVE_ONE = {AGE, "flowforge_runs_limit"} | {
    metric.name + (f"[{value}]" if value else "")
    for metric in CATALOGUE
    if metric.source == "snapshot"
    for value in (next(iter(metric.labels.values())) if metric.labels else [""])
}


@pytest.fixture
def ports() -> list[int]:
    with socket.socket() as one, socket.socket() as two:
        for probe in (one, two):
            probe.bind(("127.0.0.1", 0))
        return [probe.getsockname()[1] for probe in (one, two)]


async def scrape(port: int, seconds: float = 5) -> dict[str, float]:
    def ask() -> str:
        url = f"http://127.0.0.1:{port}/metrics"
        with urllib.request.urlopen(url, timeout=seconds) as answer:
            return str(answer.read().decode())

    return {
        sample.name + "".join(f"[{value}]" for value in sample.labels.values()): sample.value
        for family in text_string_to_metric_families(await asyncio.to_thread(ask))
        for sample in family.samples
    }


async def until(port: int, name: str, least: float) -> dict[str, float]:
    """Ask again and again. At first the port may not be open yet."""
    async with asyncio.timeout(20):
        while True:
            with suppress(OSError):
                found = await scrape(port)
                if found.get(name, -1) >= least:
                    return found
            await asyncio.sleep(0.05)


@pytest.fixture
async def parts(
    runs: Runs, engine_settings: EngineSettings, outside: Outside
) -> AsyncIterator[Parts]:
    settings = engine_settings.model_copy(update={"engine_lease_seconds": 60})
    created = Parts(runs.database, settings, {**BUILTIN_HANDLERS, **outside.handlers()})
    yield created
    await created.close()


async def prepare(runs: Runs, parts: Parts) -> str:
    """Leave something in every state, and return a run that is in progress."""
    broken = workflow(call("send", "service_failed"), edges=["start send"])
    failed = [await runs.submit(broken) for _ in range(3)]
    for run_id in failed:
        assert await play(runs, parts, run_id) == "failed"
    path = f"/failures/{failed[0]}/review"
    assert (await runs.api.put(path, json={"status": "resolved"})).status_code == 200

    retried = workflow(call("send", "service_failed", max_retries=3), edges=["start send"])
    parked = await runs.submit(retried)
    await parts.orchestrator.start_next_run()
    await parts.complete("start", "send")
    assert (await runs.steps(parked))["send"][0] == "waiting"

    active = await runs.submit(fan_out(6))
    await parts.orchestrator.start_next_run()
    await parts.complete("start")
    await parts.claim()
    await expire(runs)
    for _ in range(2):
        await parts.claim()
    await parts.dispatcher.work()  # Creates the stream.
    await parts.dispatcher.work()
    assert len(await parts.stream.read(2)) == 2
    await runs.submit(chain(1))
    for table, column, state, hours in (
        ("runs", "created_at", "pending", 1),
        ("steps", "retry_at", "waiting", 2),
        ("steps", "ready_at", "ready", 3),
    ):
        change = (
            f"UPDATE {table} SET {column} = now() - CAST(:age AS interval) WHERE state = '{state}'"  # noqa: S608
        )
        await runs.rows(change, age=timedelta(hours=hours))
    return active


async def add_workers(runs: Runs, parts: Parts) -> None:
    ready = asyncio.Event()
    for state in ("starting", "healthy", "healthy", "draining", "draining", "offline", "silent"):
        owner = uuid4()
        worker = Registration(parts.storage, owner, BUILTIN_HANDLERS, lambda: 0, ready)
        await worker.report()
        await runs.rows(
            "UPDATE workers SET state = :state, ended = :ended, "
            "expires_at = now() + CAST(:rest AS interval), "
            "heartbeat_at = now() - CAST(:age AS interval) WHERE id = :id",
            state="healthy" if state == "silent" else state,
            ended="stopped" if state == "offline" else None,
            rest=timedelta(minutes=-1 if state == "silent" else 1),
            age=timedelta(seconds={"draining": 40, "offline": 900, "silent": 900}.get(state, 1)),
            id=owner,
        )


@pytest.mark.usefixtures("retries_enabled")
async def test_the_state_is_that_of_postgresql(
    runs: Runs, parts: Parts, ports: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    active = await prepare(runs, parts)
    await add_workers(runs, parts)
    settings = parts.storage.settings.model_copy(update={"metrics_port": ports[0]})
    monkeypatch.setattr(snapshot, "INTERVAL_SECONDS", 0.05)
    collected: list[None] = []
    collect = snapshot.Snapshot.collect

    async def counted(self: snapshot.Snapshot) -> None:
        collected.append(None)
        await collect(self)

    monkeypatch.setattr(snapshot.Snapshot, "collect", counted)
    term = Term(time.monotonic(), 60)
    locking = "UPDATE runs SET claimed_at = claimed_at WHERE id = :id"
    async with metrics.measuring(settings, "orchestrator", "1"):
        assert not OF_THE_ACTIVE_ONE & (await scrape(ports[0])).keys()
        async with using(runs, active):  # A transaction that is open and does nothing.
            waiting = await queued(runs, runs.rows(locking, id=UUID(active)))
            async with showing_state(parts.storage, parts.stream, term):
                await until(ports[0], "flowforge_db_server_waiting", 1)
                found = await until(ports[0], "flowforge_failures_open", 0)
                await runs.wait(lambda: asyncio.sleep(0, len(collected) > 1))
                term.over.set()
                assert not OF_THE_ACTIVE_ONE & (await scrape(ports[0])).keys()
        await waiting
        finished = len(collected)
        await asyncio.sleep(0.3)
        assert len(collected) == finished

    assert found.keys() >= OF_THE_ACTIVE_ONE
    assert found[LEADER] == 1
    assert found["flowforge_runs_limit"] == settings.engine_max_active_runs
    numbers = {
        "runs": {"pending": 1, "running": 1, "parked": 1},
        "steps": {"ready": 3, "running": 3, "waiting": 1},
        "leases": {"active": 2, "expired": 1},
        "workers": {"starting": 1, "healthy": 2, "draining": 2, "offline": 2},
        "stream_messages": {"all": 3, "pending": 2},
    }
    for name, states in numbers.items():
        for state, number in states.items():
            assert found[f"flowforge_{name}[{state}]"] == number, (name, state)
    for name, age in {
        "oldest_pending_run": 3600,
        "oldest_overdue_step": 7200,
        "oldest_ready_step": 10_800,
        "worker_heartbeat_age": 40,
    }.items():
        assert age <= found[f"flowforge_{name}_seconds"] < age + 30, name
    assert found["flowforge_steps_overdue"] == 1
    listed = (await runs.api.get("/failures", params={"review": "open"})).json()["items"]
    assert found["flowforge_failures_open"] == len(listed) == 2
    # The same as people see.
    seen = (await runs.api.get("/operations")).json()
    assert seen["steps"]["waiting"] == 3
    assert {state: seen["workers"][state] for state in numbers["workers"]} == numbers["workers"]

    assert found["flowforge_db_server_connections[idle_in_transaction]"] == 1
    assert found["flowforge_db_server_connections[limit]"] == 100
    assert found["flowforge_db_server_waiting"] == 1
    assert 0 < found["flowforge_db_oldest_transaction_seconds"] < 30
    ((deadlocks,),) = await runs.rows(
        "SELECT deadlocks FROM pg_stat_database WHERE datname = current_database()"
    )
    assert found["flowforge_db_deadlocks_total"] == deadlocks
    for table in TABLES:
        ((size,),) = await runs.rows("SELECT pg_total_relation_size(CAST(:t AS regclass))", t=table)
        assert found[f"flowforge_db_size_bytes[{table}]"] == size


async def test_only_the_active_one_says_how_much_there_is(
    cluster: Cluster, runs: Runs, ports: list[int]
) -> None:
    """Also when a frozen one returns, and when one is killed."""
    assert runs
    first = await cluster.orchestrator("first", METRICS_PORT=str(ports[0]))
    before = await until(ports[0], "flowforge_failures_open", 0)
    assert before.keys() >= OF_THE_ACTIVE_ONE
    second = await cluster.orchestrator("second", METRICS_PORT=str(ports[1]))
    await asyncio.sleep(0.5)
    standby = await scrape(ports[1])
    assert standby[LEADER] == 0
    assert not OF_THE_ACTIVE_ONE & standby.keys()

    first.freeze()
    early = asyncio.create_task(scrape(ports[0], 20))  # Answered before anything else happens.
    await until(ports[1], LEADER, 1)
    first.thaw()
    returned = await early
    assert returned[LEADER] == 0
    assert not OF_THE_ACTIVE_ONE & returned.keys()

    async def watch(member: Member, port: int) -> list[tuple[float, float]]:
        """The moments at which it surely was the active one."""
        led = []
        while member.process.returncode is None and time.monotonic() < ending:
            asked_at = time.monotonic()
            try:
                found = await scrape(port)
            except OSError:
                break
            assert (found[LEADER] == 1) == bool(OF_THE_ACTIVE_ONE & found.keys())
            if found[LEADER]:
                led.append((asked_at, time.monotonic()))
            await asyncio.sleep(0.01)
        return led

    ending = time.monotonic() + 5
    watching = asyncio.gather(watch(first, ports[0]), watch(second, ports[1]))
    await asyncio.sleep(1)
    await second.kill()
    again, until_killed = await watching
    assert again
    assert until_killed
    assert until_killed[-1][0] < again[0][1], "two at the same time"
    assert first.said("Became the active orchestrator") == 2
    assert (await scrape(ports[0])).keys() >= {"flowforge_runs[pending]", LEADER}


async def test_a_lost_worker(cluster: Cluster, runs: Runs, ports: list[int]) -> None:
    run_id = await runs.submit(chain(1))
    gone = await cluster.orchestrator("gone")
    worker = await cluster.worker("worker", HANDLER_SECONDS="60")
    await runs.wait_for_step(run_id, "s00000", "running")
    await worker.kill()
    await gone.kill()
    await asyncio.sleep(2)  # Its lease ends after one, and nobody is there to notice it.
    await cluster.orchestrator(METRICS_PORT=str(ports[0]))
    found = await until(ports[0], "flowforge_attempts_lost_total[core.pass_through@1]", 1)
    ((late,),) = await runs.rows(
        "SELECT extract(epoch FROM finished_at - lease_expires_at)::float "
        "FROM step_attempts WHERE outcome = 'lost'"
    )
    assert found["flowforge_loss_detection_seconds_count"] == 1
    assert late > 0.9
    # Until the commit, so a little more than until it was written.
    assert late - 0.02 < found["flowforge_loss_detection_seconds_sum"] < late + 0.5
    found = await until(ports[0], "flowforge_worker_ends_total[silent]", 1)
    assert found["flowforge_worker_ends_total[silent]"] == 1
    for loop in ("orchestrator", "recovery", "dispatcher"):
        found = await until(ports[0], f"flowforge_loop_pass_seconds_count[{loop}]", 2)
        assert abs(time.time() - found[f"flowforge_loop_last_success_seconds[{loop}]"]) < 5


async def test_a_snapshot_that_fails_stops_nothing(
    engine_settings: EngineSettings,
    runs: Runs,
    ports: list[int],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    settings = engine_settings.model_copy(update={"metrics_port": ports[0]})
    monkeypatch.setattr(snapshot, "INTERVAL_SECONDS", 0.05)
    works, server = snapshot.STATE, snapshot.SERVER

    def warnings() -> list[object]:
        return [
            vars(record)["part"]
            for record in caplog.records
            if record.getMessage() == "Numbers are missing"
        ]

    async with running(settings):
        await until(ports[0], "flowforge_failures_open", 0)
        # One is too slow, and another one isn't allowed or doesn't exist.
        monkeypatch.setattr(snapshot, "STATE", text("SELECT pg_sleep(60) AS steps_overdue"))
        monkeypatch.setattr(snapshot, "SERVER", text("SELECT 1 FROM missing_view"))
        for _ in range(3):
            assert await runs.finish(await runs.submit(chain(30))) == "succeeded"
        old = await until(ports[0], AGE, 3)
        assert old["flowforge_runs[pending]"] == 0  # Still there.
        assert old[LEADER] == 1
        assert sorted(warnings()) == ["server", "state"]  # type: ignore[type-var]
        passes = "flowforge_loop_pass_seconds"
        for loop in ("orchestrator", "recovery", "dispatcher"):
            count = old[f"{passes}_count[{loop}]"]
            assert old[f"{passes}_bucket[2.5][{loop}]"] == count > 20
        monkeypatch.setattr(snapshot, "STATE", works)
        monkeypatch.setattr(snapshot, "SERVER", server)
        async with asyncio.timeout(5):
            while (await scrape(ports[0]))[AGE] > 1:  # noqa: ASYNC110 - it is in another thread
                await asyncio.sleep(0.05)
    assert sorted(warnings()) == ["server", "state"]  # type: ignore[type-var]


async def test_what_is_asked_rarely_is_never_shown_when_it_is_old(
    engine_settings: EngineSettings, ports: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its age isn't that of the other numbers."""
    name = "flowforge_failures_open"
    settings = engine_settings.model_copy(update={"metrics_port": ports[0]})
    monkeypatch.setattr(snapshot, "INTERVAL_SECONDS", 0.05)
    monkeypatch.setattr(snapshot, "RARE_SECONDS", 0.05)
    monkeypatch.setattr(snapshot, "RARE_AGAIN_SECONDS", 0.05)
    works = snapshot.FAILURES
    async with running(settings):
        await until(ports[0], name, 0)
        monkeypatch.setattr(snapshot, "FAILURES", text("SELECT 1 / 0 AS failures_open"))
        async with asyncio.timeout(5):
            while name in (found := await scrape(ports[0])):  # noqa: ASYNC110 - it is in another thread
                await asyncio.sleep(0.05)
        assert found[LEADER] == 1
        assert found[AGE] < 5
        monkeypatch.setattr(snapshot, "FAILURES", works)
        await until(ports[0], name, 0)
