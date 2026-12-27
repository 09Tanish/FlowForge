"""What a process measures about its use of PostgreSQL."""

import asyncio
import socket
from collections.abc import AsyncIterator, Callable
from contextlib import suppress
from uuid import UUID

import pytest
from engines import Parts, Runs, chain, expire, queued, using
from outages import Gate
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from flowforge_api.config import ApiSettings
from flowforge_engine.config import EngineSettings
from flowforge_shared import metrics
from flowforge_shared.database import OwnConnection, create_engine, ping_database, transaction
from flowforge_shared.runs import _counting, cancel_run, load_locked_run

Number = Callable[..., float]
ONE = text("SELECT 1")
SLOW = text("SELECT pg_sleep(5)")


@pytest.fixture
async def number(settings: ApiSettings) -> AsyncIterator[Number]:
    """It has to come first, because only an engine that is created later is measured."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]

    def find(name: str, **labels: str) -> float:
        assert metrics._active
        return metrics._active.registry.get_sample_value(f"flowforge_{name}", labels) or 0

    async with metrics.measuring(settings.model_copy(update={"metrics_port": port}), "all", "1"):
        yield find


@pytest.fixture
async def database(settings: ApiSettings) -> AsyncIterator[AsyncEngine]:
    assert metrics.is_on()
    created = create_engine(settings.model_copy(update={"database_pool_size": 2}))
    yield created
    await created.dispose()


async def test_the_commit_decides(number: Number, database: AsyncEngine) -> None:
    happened: list[str] = []

    def ended(result: str) -> float:
        return number("db_transaction_seconds_count", operation="save", result=result)

    def statements() -> float:
        return number("db_statement_seconds_count", operation="save")

    async with transaction(database, 5, "save") as session:
        await session.execute(ONE)
        async with session.begin_nested():  # Its end isn't the commit.
            metrics.when_committed(lambda: happened.append("committed"))
        assert ended("committed") == 0
        async with transaction(database, 5, "load") as other:
            await other.execute(ONE)
        await session.execute(ONE)
        assert happened == []
    assert happened == ["committed"]
    assert (ended("committed"), ended("failed")) == (1, 0)
    assert statements() == 2  # Without that of the other one, and without SAVEPOINT.
    assert number("db_statement_seconds_count", operation="load") == 1

    # A statement that fails counts once, and so does its transaction.
    with pytest.raises(DBAPIError):
        async with transaction(database, 5, "save") as session:
            metrics.when_committed(lambda: happened.append("rolled back"))
            await session.execute(text("SELECT 1 / 0"))
    assert (ended("committed"), ended("failed"), statements()) == (1, 1, 3)

    # PostgreSQL may refuse the commit itself.
    with pytest.raises(DBAPIError):
        async with transaction(database, 5, "save") as session:
            metrics.when_committed(lambda: happened.append("refused"))
            unique = "CREATE TEMP TABLE t (a int UNIQUE DEFERRABLE INITIALLY DEFERRED)"
            await session.execute(text(unique))
            await session.execute(text("INSERT INTO t VALUES (1), (1)"))
    assert (ended("committed"), ended("failed"), statements()) == (1, 2, 5)
    assert number("dependency_up", dependency="postgres") == 1  # Each refusal was an answer.

    # The time limit cancels the statement, which has taken that long.
    before = number("db_statement_seconds_sum", operation="save")
    with pytest.raises(TimeoutError):
        async with transaction(database, 0.3, "save") as session:
            metrics.when_committed(lambda: happened.append("too late"))
            await session.execute(SLOW)
    assert (ended("committed"), ended("failed"), statements()) == (1, 3, 6)
    assert number("db_statement_seconds_sum", operation="save") - before > 0.2
    assert happened == ["committed"]


async def test_an_error_before_the_first_statement_says_nothing(
    number: Number, database: AsyncEngine
) -> None:
    with pytest.raises(OSError, match="of the caller"):
        async with transaction(database, 5, "save"):
            raise ConnectionResetError("of the caller")
    for result in ("committed", "failed"):
        assert not number("db_transaction_seconds_count", operation="save", result=result)


async def test_the_pool(number: Number, database: AsyncEngine, settings: ApiSettings) -> None:
    def pool() -> list[float]:
        return [number("db_pool_connections", state=state) for state in ("used", "idle", "limit")]

    assert pool() == [0, 0, 2]
    async with database.connect(), database.connect():
        assert pool() == [2, 0, 2]
        assert number("db_checkout_seconds_count") == 2
        before = number("db_checkout_seconds_sum")
        with pytest.raises(TimeoutError):
            async with transaction(database, 0.3, "save") as session:
                await session.execute(ONE)
        assert number("db_checkout_seconds_count") == 3
        assert number("db_checkout_seconds_sum") - before > 0.2
    # A wait for the pool is neither a statement nor a part of the transaction.
    assert not number("db_statement_seconds_count", operation="save")
    assert not number("db_transaction_seconds_count", operation="save", result="failed")
    assert pool() == [0, 2, 2]
    second = create_engine(settings.model_copy(update={"database_pool_size": 5}))
    await ping_database(second)
    assert pool() == [0, 3, 7]
    await second.dispose()
    assert pool() == [0, 2, 2]
    await database.dispose()
    assert pool() == [0, 0, 0]
    await ping_database(database)  # It still works.
    await database.dispose()


async def test_the_lock_on_a_run(
    number: Number, runs: Runs, engine_settings: EngineSettings
) -> None:
    def locks(operation: str) -> list[float]:
        """How often somebody waited and held, and for how long."""
        return [
            number(f"db_run_lock_{what}_seconds_{part}", operation=operation)
            for part in ("count", "sum")
            for what in ("wait", "held")
        ]

    # So the recovery queues for 0.2 seconds.
    settings = engine_settings.model_copy(update={"database_timeout_seconds": 2})
    parts = Parts(runs.database, settings)
    run_id = await runs.submit(chain(1))
    await parts.orchestrator.start_next_run()
    assert number("state_loads_total", how="complete") == 1

    async with using(runs, run_id):
        claiming = await queued(runs, parts.claim())
        await asyncio.sleep(0.3)
        assert locks("claim") == [0, 0, 0, 0]
    claim = await claiming
    waited, held, seconds, held_seconds = locks("claim")
    assert (waited, held) == (1, 1)
    assert seconds > 0.3 > held_seconds > 0
    # The transaction includes the wait.
    lasted = number("db_transaction_seconds_sum", operation="claim", result="committed")
    assert lasted > seconds
    assert number("state_loads_total", how="remembered") == 1

    # Another worker continues, so this one has to catch up.
    await Parts(runs.database, settings).worker._handle(claim)
    assert locks("save")[:2] == [1, 1]
    before = number("state_loads_total", how="caught_up")
    claim = await parts.claim()
    assert number("state_loads_total", how="caught_up") == before + 1

    # The recovery gives up after lock_timeout. It has waited, but never held the lock.
    await expire(runs)
    async with using(runs, run_id):
        assert await parts.orchestrator.end_next_lost_attempt()
    waited, held, seconds, _ = locks("recover")
    assert (waited, held) == (1, 0)
    assert seconds > 0.15
    assert number("dependency_up", dependency="postgres") == 1
    parts.orchestrator._had_turn.clear()
    assert await parts.orchestrator.end_next_lost_attempt()
    assert locks("recover")[:2] == [2, 1]

    remembered = number("state_loads_total", how="remembered")
    with suppress(LookupError):
        async with transaction(runs.database, 5, "load") as session:
            await load_locked_run(session, UUID(run_id), parts.storage.states.get)
            raise LookupError  # The state was loaded, whatever comes next.
    assert number("state_loads_total", how="remembered") == remembered + 1

    # A deadline that is over in a busy run.
    parts.orchestrator._overdue[UUID(run_id)] = False
    await parts.orchestrator.continue_next_overdue_run()
    assert locks("wake")[:2] == [1, 1]

    async with transaction(runs.database, 5) as session:
        await cancel_run(session, UUID(run_id))
        await asyncio.sleep(0.2)
        assert locks("cancel")[:2] == [1, 0]
    waited, held, seconds, held_seconds = locks("cancel")
    assert (waited, held) == (1, 1)
    assert held_seconds > 0.2 > seconds
    await asyncio.gather(*_counting)  # Of the cancelled steps, which has a connection too.


async def test_an_outage(number: Number, settings: ApiSettings, postgres_gate: Gate) -> None:
    def outages() -> tuple[float, float]:
        up = number("dependency_up", dependency="postgres")
        return up, number("dependency_outage_seconds_count", dependency="postgres")

    changes = {"postgres_port": postgres_gate.port, "dependency_timeout_seconds": 0.5}
    database = create_engine(settings.model_copy(update=changes))

    async def use() -> None:
        async with transaction(database, 0.5, "load") as session:
            await session.execute(ONE)

    try:
        await use()
        assert outages() == (1, 0)
        postgres_gate.close()
        for _ in range(2):
            with pytest.raises((OSError, DBAPIError)):
                await use()
            assert outages() == (0, 0)
        postgres_gate.open()
        await use()
        assert outages() == (1, 1)
        # Nothing answers. The API limits the time of a ping by cancelling it.
        postgres_gate.mute()
        with pytest.raises(TimeoutError):
            async with asyncio.timeout(0.3):
                await ping_database(database)
        assert outages() == (0, 1)
        postgres_gate.open()
        await ping_database(database)
        assert outages() == (1, 2)
    finally:
        await database.dispose()


async def test_the_leadership_notices_an_outage_too(
    number: Number, settings: ApiSettings, postgres_gate: Gate
) -> None:
    """A standby has only this connection. Its last transaction may have failed long ago."""
    through = settings.model_copy(update={"postgres_port": postgres_gate.port})

    def up() -> float:
        return number("dependency_up", dependency="postgres")

    connection = await OwnConnection.open(through)
    assert up() == 1
    postgres_gate.close()
    with pytest.raises(OSError):
        await connection.ask("SELECT 1", seconds=1)
    await connection.close(1)  # Says nothing: the connection has ended already.
    assert up() == 0
    postgres_gate.open()
    connection = await OwnConnection.open(through)
    assert up() == 1
    metrics.dependency("postgres", works=False)
    assert await connection.ask("SELECT 1", seconds=1) == 1
    assert up() == 1
    await connection.close(1)


async def test_being_slow_or_busy_is_no_outage(number: Number, database: AsyncEngine) -> None:
    def up() -> float:
        return number("dependency_up", dependency="postgres")

    async def hold() -> None:
        async with transaction(database, 5, "load") as session:
            await session.execute(text("SELECT pg_sleep(1)"))

    with pytest.raises(DBAPIError):
        async with transaction(database, 5, "snapshot") as session:
            await session.execute(text("SELECT set_config('statement_timeout', '50', true)"))
            await session.execute(SLOW)
    assert up() == 1

    holding = [asyncio.create_task(hold()) for _ in range(2)]  # All connections of the pool.
    await asyncio.sleep(0.3)
    with pytest.raises(TimeoutError):
        async with transaction(database, 0.2, "load") as session:
            await session.execute(ONE)
    assert up() == 1
    await asyncio.gather(*holding)
    assert number("dependency_outage_seconds_count", dependency="postgres") == 0

    # A statement that never ends may be an outage.
    with pytest.raises(TimeoutError):
        async with transaction(database, 0.2, "load") as session:
            await session.execute(SLOW)
    assert up() == 0
