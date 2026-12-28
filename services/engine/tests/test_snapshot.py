"""Who may show the state, and how long a pass of a loop takes, without PostgreSQL and Redis."""

import asyncio
import socket
from collections.abc import AsyncIterator
from time import monotonic, time
from typing import cast

import pytest

from flowforge_engine import snapshot
from flowforge_engine.config import EngineSettings
from flowforge_engine.leadership import Term
from flowforge_engine.snapshot import Snapshot
from flowforge_engine.storage import Loop, Storage
from flowforge_engine.stream import TaskStream
from flowforge_shared import metrics
from flowforge_shared.database import create_engine

RUNS = {"flowforge_runs": {"pending": 1}}


@pytest.fixture
async def storage() -> AsyncIterator[Storage]:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    settings = EngineSettings.model_validate(
        {
            "postgres_host": "db",
            "postgres_user": "user",
            "postgres_password": "secret",
            "postgres_db": "db",
            "redis_host": "redis",
            "redis_password": "secret",
            "engine_poll_seconds": 0.01,
            "metrics_port": port,
        }
    )
    async with metrics.measuring(settings, "all", "1"):
        yield Storage(create_engine(settings), settings)


def lines(name: str) -> list[str]:
    assert metrics._active
    return [line for line in metrics._active.text().decode().splitlines() if line.startswith(name)]


def value(series: str) -> float:
    (line,) = lines(series)
    return float(line.rpartition(" ")[2])


def test_the_state_is_hidden_as_soon_as_the_time_is_over(storage: Storage) -> None:
    """Nobody has noticed it yet, as in a process that was frozen."""
    term = Term(monotonic(), 100)
    storage.monitor.lead(term.is_running)
    storage.monitor.publish(RUNS)
    assert lines("flowforge_runs{") == ['flowforge_runs{state="pending"} 1.0']
    term.extend(monotonic() - 100)
    assert not term.over.is_set()
    assert not lines("flowforge_runs{")
    assert not lines("flowforge_snapshot_age")
    assert value("flowforge_leader") == 0


async def test_a_pass_is_measured_without_its_waiting(storage: Storage) -> None:
    stopping = asyncio.Event()
    loop = Loop("worker", storage, stopping)
    passes = 0

    async def work() -> bool:
        nonlocal passes
        passes += 1
        if passes == 3:
            stopping.set()
            loop.wake.set()
            raise RuntimeError
        await loop.unless_stopping(asyncio.sleep(0.3))
        await asyncio.sleep(0.02)
        return True

    await loop.run(work)
    assert value('flowforge_loop_pass_seconds_count{loop="worker"}') == 3  # Also what failed.
    assert 0.03 < value('flowforge_loop_pass_seconds_sum{loop="worker"}') < 0.25
    last = value('flowforge_loop_last_success_seconds{loop="worker"}')
    assert 0 <= time() - last < 5


async def test_a_loop_that_only_listens_has_no_numbers(
    storage: Storage, caplog: pytest.LogCaptureFixture
) -> None:
    stopping = asyncio.Event()

    async def work() -> bool:
        stopping.set()
        return True

    await Loop("listener", storage, stopping).run(work)
    assert not lines('flowforge_loop_pass_seconds_count{loop="listener"}')
    assert "could not be measured" not in caplog.text


async def test_what_is_rare_stays_rare_when_it_fails(
    storage: Storage, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A query that is always too slow would otherwise load PostgreSQL with every snapshot."""
    asked = []

    async def ask(_: Snapshot, query: object) -> snapshot.Values:
        asked.append(query)
        if query is snapshot.FAILURES:
            raise TimeoutError
        return {}

    async def nothing(_: Snapshot) -> snapshot.Values:
        return {}

    monkeypatch.setattr(Snapshot, "_ask", ask)
    monkeypatch.setattr(Snapshot, "_ask_redis", nothing)
    term = Term(monotonic(), 100)
    storage.monitor.lead(term.is_running)
    state = Snapshot(storage, cast(TaskStream, None), term)
    await state.collect()
    await state.collect()
    assert asked.count(snapshot.STATE) == 2
    assert asked.count(snapshot.FAILURES) == 1
    monkeypatch.setattr(snapshot, "monotonic", lambda: monotonic() + 61)
    await state.collect()
    assert asked.count(snapshot.FAILURES) == 2
