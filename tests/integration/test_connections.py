"""Connections that end, and too few of them, with a real PostgreSQL."""

import asyncio
from collections import Counter

import pytest
from engines import Parts, Runs, chain
from sqlalchemy import event, text
from sqlalchemy.exc import DisconnectionError
from test_worker_registry import registration

from flowforge_engine import registry
from flowforge_engine.config import EngineSettings
from flowforge_engine.monitoring import Happened
from flowforge_shared import metrics
from flowforge_shared.database import (
    LEADER_LOCK,
    OwnConnection,
    create_engine,
    is_unavailable,
    transaction,
)

pytestmark = pytest.mark.usefixtures("nothing_remains")

TERMINATE = """
    SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity
    WHERE datname = current_database() AND pid <> pg_backend_pid()
"""


async def test_no_request_fails_because_its_connection_has_just_ended(runs: Runs) -> None:
    """For a few milliseconds, the driver has heard of the end and still calls the connection open.

    The requests before fill the pool, and the pauses hit that moment again and again.
    """
    path = f"/runs/{await runs.submit(chain(1))}"
    seen: Counter[int] = Counter()
    for turn in range(120):
        await asyncio.gather(*(runs.api.get(path) for _ in range(5)))
        await runs.rows(TERMINATE)
        await asyncio.sleep(turn % 20 * 0.0002)
        seen[(await runs.api.get(path)).status_code] += 1
    assert seen == {200: 120}


@pytest.mark.parametrize("measured", [False, True])
async def test_connections_that_end_again_and_again_are_an_outage(
    engine_settings: EngineSettings, monkeypatch: pytest.MonkeyPatch, *, measured: bool
) -> None:
    """The pool tries another connection, and then gives up with an error of another kind."""
    monkeypatch.setattr(metrics, "is_on", lambda: measured)
    engine = create_engine(engine_settings)

    @event.listens_for(engine.sync_engine, "checkout")
    def ended(*_: object) -> None:
        raise DisconnectionError

    with pytest.raises(ConnectionResetError) as error:
        async with transaction(engine, 5) as session:
            await session.execute(text("SELECT 1"))
    assert is_unavailable(error.value)
    await engine.dispose()


async def test_a_lock_of_its_own_reports_an_ended_connection_as_such(
    runs: Runs, engine_settings: EngineSettings
) -> None:
    for turn in range(40):
        own = await OwnConnection.open(engine_settings)
        await runs.rows(TERMINATE)
        await asyncio.sleep(turn % 20 * 0.0002)
        with pytest.raises(OSError):
            await own.ask("SELECT pg_try_advisory_lock($1)", LEADER_LOCK + 1, seconds=5)
        await own.close(1)


async def test_a_pool_in_use_is_reported_once(
    engine_settings: EngineSettings, caplog: pytest.LogCaptureFixture
) -> None:
    engine = create_engine(engine_settings.model_copy(update={"database_pool_size": 1}))
    async with engine.connect() as first:
        assert await first.scalar(text("SELECT 1")) == 1
        for _ in range(2):
            with pytest.raises(TimeoutError):
                async with transaction(engine, 0.1) as session:
                    await session.execute(text("SELECT 1"))
    await engine.dispose()
    said = [vars(record) for record in caplog.records if "in use" in record.message]
    assert [(one["event"], one["used"], one["limit"]) for one in said] == [("pool_exhausted", 1, 1)]


async def test_too_many_workers_for_postgres_are_reported_once(
    runs: Runs, engine_settings: EngineSettings
) -> None:
    parts = Parts(runs.database, engine_settings)
    for _ in range(3):
        await registration(parts).report()
    assert not await registry.check_connections(parts.storage, was_short=False)
    await runs.rows("UPDATE workers SET capacity = 40")
    assert await registry.check_connections(parts.storage, was_short=False)
    assert await registry.check_connections(parts.storage, was_short=True)
    assert parts.storage.monitor.total(Happened.CONNECTIONS_SHORT) == 1
    await parts.close()
