"""The numbers of a process, without PostgreSQL and Redis."""

import asyncio
import gc
import logging
import socket
import threading
import urllib.error
import urllib.request
from collections.abc import AsyncIterator, Iterator
from contextlib import suppress

import pytest
from prometheus_client.parser import text_string_to_metric_families
from sqlalchemy.ext.asyncio import create_async_engine

from flowforge_shared import metrics
from flowforge_shared.config import Settings
from flowforge_shared.database import OwnConnection, _MeasuredPool, _Pool, create_engine
from flowforge_shared.logging import JsonFormatter
from flowforge_shared.metrics import Metrics

CLAIMS = "flowforge_claims_total"


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def settings(port: int | None) -> Settings:
    return Settings.model_validate(
        {
            "postgres_host": "nowhere",
            "postgres_user": "u",
            "postgres_password": "secret",
            "postgres_db": "d",
            "metrics_port": port,
        }
    )


def samples(text: str) -> dict[str, float]:
    return {
        sample.name + "".join(f"[{value}]" for value in sample.labels.values()): sample.value
        for family in text_string_to_metric_families(text)
        for sample in family.samples
    }


@pytest.fixture
def port() -> int:
    return free_port()


@pytest.fixture
async def worker(port: int) -> AsyncIterator[str]:
    async with metrics.measuring(settings(port), "worker", "1.2.3"):
        yield f"http://127.0.0.1:{port}/metrics"


@pytest.fixture
async def orchestrator(port: int) -> AsyncIterator[str]:
    async with metrics.measuring(settings(port), "orchestrator", "1.2.3"):
        yield f"http://127.0.0.1:{port}/metrics"


async def scrape(url: str) -> dict[str, float]:
    def ask() -> str:
        with urllib.request.urlopen(url, timeout=5) as answer:  # noqa: S310 - our own
            return str(answer.read().decode())

    return samples(await asyncio.to_thread(ask))


@pytest.fixture
def silent() -> Iterator[None]:
    assert not metrics.is_on()
    yield
    assert not metrics.is_on()


async def test_nothing_is_measured_without_a_port(silent: None) -> None:
    async with metrics.measuring(settings(None), "worker", "1.2.3"):
        assert not metrics.is_on()
        metrics.count("no such metric")
        metrics.when_committed(lambda: pytest.fail("there is nothing to measure"))


async def test_an_empty_port_is_none() -> None:
    assert settings("").metrics_port is None  # type: ignore[arg-type]


async def test_the_numbers_can_be_read(worker: str) -> None:
    metrics.count(CLAIMS, result="accepted")
    metrics.count(CLAIMS, 2, result="accepted")
    metrics.observe("flowforge_db_checkout_seconds", 0.02)
    found = await scrape(worker)
    assert found[f"{CLAIMS}[accepted]"] == 3
    assert found[f"{CLAIMS}[declined]"] == 0  # So that the first one is an increase.
    assert found["flowforge_db_checkout_seconds_count"] == 1
    assert found["flowforge_db_checkout_seconds_bucket[0.025]"] == 1
    assert found["flowforge_db_checkout_seconds_bucket[0.01]"] == 0
    assert found["flowforge_build_info[worker][1.2.3]"] == 1
    assert found["flowforge_process_threads"] >= 2
    assert not [name for name in found if name.endswith("_created")]
    assert {name for name in found if name.startswith("process_")} == {
        "process_cpu_seconds_total",
        "process_resident_memory_bytes",
        "process_open_fds",
        "process_start_time_seconds",
    }


@pytest.mark.parametrize("path", ["", "/", "/metrics/", "/other"])
async def test_only_one_path_exists(worker: str, path: str) -> None:
    url = worker.removesuffix("/metrics") + path

    def ask() -> None:
        urllib.request.urlopen(url, timeout=5)  # noqa: S310 - our own

    with pytest.raises(urllib.error.HTTPError, match="404") as refused:
        await asyncio.to_thread(ask)
    refused.value.close()


async def test_slow_readers_do_not_use_up_the_process(worker: str, port: int) -> None:
    def begin() -> socket.socket:
        reader = socket.create_connection(("127.0.0.1", port), timeout=2)
        reader.sendall(b"GET /metr")  # And never the rest.
        return reader

    readers = [await asyncio.to_thread(begin) for _ in range(metrics.MAX_READERS)]
    refused = await asyncio.to_thread(begin)
    with suppress(ConnectionResetError):  # Depends on whether its bytes were there already.
        assert await asyncio.to_thread(refused.recv, 1) == b""
    serving = [thread for thread in threading.enumerate() if "process_request" in thread.name]
    assert len(serving) == metrics.MAX_READERS
    for reader in (*readers, refused):
        reader.close()
    async with asyncio.timeout(5):
        while True:
            with suppress(OSError):
                assert await scrape(worker)
                break
            await asyncio.sleep(0.01)


async def test_a_wrong_value_is_no_label_and_no_problem(
    worker: str, caplog: pytest.LogCaptureFixture
) -> None:
    for _ in range(3):
        metrics.count(CLAIMS, result="secret-id")
    metrics.count("flowforge_handlers_abandoned_total", node_type="customer.secret-id@1")
    metrics.count("flowforge_no_such_metric")
    found = await scrape(worker)
    assert not [name for name in found if "secret-id" in name]
    assert found["flowforge_handlers_abandoned_total[other]"] == 1
    # Once for each metric, and without the value.
    assert [record.getMessage() for record in caplog.records if record.levelno > logging.INFO] == [
        "Something could not be measured"
    ] * 2
    assert "secret-id" not in caplog.text


async def test_a_role_without_the_metric_ignores_it(
    worker: str, caplog: pytest.LogCaptureFixture
) -> None:
    metrics.count("flowforge_runs_created_total", kind="new")
    assert "flowforge_runs_created_total[new]" not in await scrape(worker)
    assert not [record for record in caplog.records if record.levelno > logging.INFO]


async def test_a_snapshot_belongs_to_the_active_orchestrator(orchestrator: str) -> None:
    metrics.publish({"flowforge_runs": {"pending": 1}})
    before = await scrape(orchestrator)
    assert before["flowforge_leader"] == 0
    assert "flowforge_runs[pending]" not in before
    assert "flowforge_snapshot_age_seconds" not in before
    metrics.lead()
    metrics.publish({"flowforge_runs": {"pending": 2}, "flowforge_db_deadlocks_total": 7})
    during = await scrape(orchestrator)
    assert (during["flowforge_leader"], during["flowforge_runs[pending]"]) == (1, 2)
    assert during["flowforge_db_deadlocks_total"] == 7
    assert during["flowforge_snapshot_age_seconds"] < 5
    metrics.stop_leading()
    after = await scrape(orchestrator)
    assert before.keys() == after.keys()


async def test_a_source_that_fails_hides_only_itself(
    worker: str, caplog: pytest.LogCaptureFixture
) -> None:
    def fail() -> float:
        raise RuntimeError("secret")

    metrics.read("flowforge_worker_places", fail)
    forget = [metrics.read("flowforge_worker_messages_received", lambda: 2) for _ in range(2)]
    found = await scrape(worker)
    assert found["flowforge_worker_messages_received"] == 4
    assert "flowforge_worker_places" not in found
    (entry,) = (record for record in caplog.records if record.levelno > logging.INFO)
    assert "secret" not in JsonFormatter().format(entry)
    forget[0]()
    forget[0]()
    assert (await scrape(worker))["flowforge_worker_messages_received"] == 2


async def test_an_outage_has_a_length(worker: str) -> None:
    metrics.dependency("redis", works=True)
    for _ in range(3):
        metrics.dependency("redis", works=False)
    down = await scrape(worker)
    metrics.dependency("redis", works=True)
    up = await scrape(worker)
    name = "flowforge_dependency_outage_seconds_count[redis]"
    assert (down["flowforge_dependency_up[redis]"], up["flowforge_dependency_up[redis]"]) == (0, 1)
    assert (down.get(name, 0), up[name]) == (0, 1)


async def test_a_standby_knows_whether_postgresql_answers(orchestrator: str) -> None:
    unreachable = settings(None).model_copy(
        update={"postgres_host": "127.0.0.1", "postgres_port": free_port()}
    )
    with pytest.raises(OSError):
        await OwnConnection.open(unreachable)
    assert (await scrape(orchestrator))["flowforge_dependency_up[postgres]"] == 0


async def test_what_is_rolled_back_is_not_counted(worker: str) -> None:
    for commits in (True, False):
        with metrics.unit_of("claim") as unit:
            metrics.when_committed(lambda: metrics.count(CLAIMS, result="accepted"))
            if commits and unit:
                unit.commit(None)
    assert (await scrape(worker))[f"{CLAIMS}[accepted]"] == 1


async def test_notes_are_entered_together_and_none_is_lost(worker: str) -> None:
    """From several threads, while others read. Few of them wait at any time."""
    active = metrics._active
    assert active
    name, most = "flowforge_db_statement_seconds", 0

    def work() -> None:
        nonlocal most
        for _ in range(5_000):
            metrics.observe(name, 0.25, operation="claim")
            metrics.count(CLAIMS, result="accepted")
            most = max(most, len(active.notes))

    threads = [asyncio.create_task(asyncio.to_thread(work)) for _ in range(4)]
    while not all(thread.done() for thread in threads):
        await scrape(worker)
    metrics.observe(name, 0.25, operation="claim")
    assert len(active.notes) > 0
    found = await scrape(worker)
    assert found[f"{name}_count[claim]"] == 20_001
    assert found[f"{name}_sum[claim]"] == 5_000.25
    assert found[f"{CLAIMS}[accepted]"] == 20_000
    assert not active.notes
    assert most <= metrics.NOTES_AT_ONCE + 4


async def test_a_collection_is_measured_later(worker: str) -> None:
    gc.collect()
    async with asyncio.timeout(3):
        while not (await scrape(worker)).get("flowforge_gc_pause_seconds_count[2]"):  # noqa: ASYNC110
            await asyncio.sleep(0.1)
    assert (await scrape(worker))["flowforge_event_loop_delay_seconds_count"] >= 1


async def test_a_port_in_use_stops_nothing(port: int, caplog: pytest.LogCaptureFixture) -> None:
    with socket.socket() as other:
        other.bind(("127.0.0.1", port))
        other.listen()
        async with metrics.measuring(settings(port), "worker", "1"):
            assert not metrics.is_on()
    assert "Metrics are not available" in caplog.text


async def test_the_port_is_free_afterwards(port: int) -> None:
    callbacks = len(gc.callbacks)
    for _ in range(2):
        async with metrics.measuring(settings(port), "worker", "1"):
            assert metrics.is_on()
    assert not metrics.is_on()
    assert len(gc.callbacks) == callbacks


@pytest.mark.parametrize("role", ["api", "all", "orchestrator", "worker"])
async def test_every_metric_can_exist(role: str) -> None:
    assert Metrics(role, "1").text()  # type: ignore[arg-type]


def answer() -> None:
    """A statement that works."""


def refuse() -> None:
    raise LookupError


async def test_whoever_locks_a_run_waits_and_holds(worker: str) -> None:
    def lock(operation: str, *, works: bool, commits: bool) -> None:
        with metrics.unit_of(operation) as unit, suppress(LookupError):
            assert unit
            metrics.execute_measured(answer)  # An earlier statement is no wait.
            with metrics.locking():
                metrics.execute_measured(answer if works else refuse)
            metrics.execute_measured(answer)  # Neither is a later one.
            if commits:
                unit.commit(None)

    lock("save", works=True, commits=True)
    lock("save", works=True, commits=False)
    lock("save", works=False, commits=False)
    lock("request", works=True, commits=True)
    metrics.execute_measured(answer)
    with suppress(LookupError):
        metrics.execute_measured(refuse)
    found = await scrape(worker)
    assert found["flowforge_db_run_lock_wait_seconds_count[save]"] == 3
    assert found["flowforge_db_run_lock_held_seconds_count[save]"] == 1
    assert found["flowforge_db_run_lock_held_seconds_count[cancel]"] == 1
    assert found["flowforge_db_statement_seconds_count[save]"] == 8
    assert found["flowforge_db_statement_seconds_count[request]"] == 5
    assert found["flowforge_db_transaction_seconds_count[save][committed]"] == 1
    assert found["flowforge_db_transaction_seconds_count[save][failed]"] == 2


async def test_a_task_has_the_unit_of_its_own_transaction(worker: str) -> None:
    async def other() -> None:
        with metrics.unit_of("load"):
            await asyncio.sleep(0)
            await asyncio.to_thread(use)

    def use() -> None:
        metrics.execute_measured(answer)

    with metrics.unit_of("claim"):
        task = asyncio.create_task(other())
        await asyncio.sleep(0)
        use()
        await task
        use()
    assert metrics.current_unit() is None
    found = await scrape(worker)
    assert found["flowforge_db_statement_seconds_count[claim]"] == 2
    assert found["flowforge_db_statement_seconds_count[load]"] == 1


@pytest.mark.parametrize("pool", [_Pool, _MeasuredPool])
async def test_the_pool_only_logs_problems(
    pool: type[_Pool], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    engine = create_async_engine("postgresql+asyncpg://nowhere/x", poolclass=pool)
    await engine.dispose()
    assert caplog.records == []


async def test_an_engine_without_metrics_is_the_usual_one() -> None:
    engine = create_engine(settings(None))
    assert type(engine.pool) is _Pool  # It only translates one error, and measures nothing.
    assert not engine.sync_engine.dialect.dispatch.do_execute
