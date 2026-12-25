import asyncio
import gc
import os
import signal
import time
from pathlib import Path

import pytest

from flowforge_engine.config import EngineSettings
from flowforge_engine.healthcheck import MAX_AGE_SECONDS, is_healthy
from flowforge_engine.main import run_engine, run_until_signal
from flowforge_engine.storage import Cache


def test_healthy_means_that_all_loops_worked_lately(tmp_path: Path) -> None:
    assert not is_healthy(tmp_path)
    (tmp_path / "worker").touch()
    assert not is_healthy(tmp_path)
    (tmp_path / "orchestrator").touch()
    assert not is_healthy(tmp_path)
    (tmp_path / "recovery").touch()
    assert not is_healthy(tmp_path)
    (tmp_path / "dispatcher").touch()
    assert is_healthy(tmp_path)
    old = time.time() - MAX_AGE_SECONDS - 1
    os.utime(tmp_path / "worker", (old, old))
    assert not is_healthy(tmp_path)


def test_each_role_only_answers_for_its_own_parts(tmp_path: Path) -> None:
    (tmp_path / "worker").touch()
    assert is_healthy(tmp_path, "worker")
    assert not is_healthy(tmp_path, "orchestrator")
    (tmp_path / "orchestrator").touch()
    assert not is_healthy(tmp_path, "orchestrator")
    (tmp_path / "recovery").touch()
    assert not is_healthy(tmp_path, "orchestrator")
    (tmp_path / "dispatcher").touch()
    (tmp_path / "worker").unlink()
    assert is_healthy(tmp_path, "orchestrator")
    assert not is_healthy(tmp_path, "worker")


def test_the_cache_drops_what_was_not_used_for_longest() -> None:
    cache: Cache[str, str] = Cache(max_steps=10)
    cache.put("a", "A", 4)
    cache.put("b", "B", 4)
    assert cache.get("a") == "A"
    cache.put("c", "C", 4)
    assert (cache.get("a"), cache.get("b"), cache.get("c")) == ("A", None, "C")
    cache.put("a", "A2", 6)  # Replaced, and not counted twice.
    assert (cache.get("a"), cache.get("c")) == ("A2", "C")
    cache.put("large", "L", 100)  # A single one may be larger than everything.
    assert (cache.get("a"), cache.get("large")) == (None, "L")
    cache.remove("large")
    cache.remove("large")
    cache.put("d", "D", 10)
    cache.put("e", "E", 0)
    assert (cache.get("d"), cache.get("e")) == ("D", "E")


@pytest.fixture
def settings(tmp_path: Path) -> EngineSettings:
    return EngineSettings(
        postgres_host="127.0.0.1",
        postgres_port=1,  # Nothing listens there.
        postgres_user="user",
        postgres_password="hidden-password",
        postgres_db="db",
        redis_host="127.0.0.1",
        redis_port=1,
        redis_password="hidden-password",
        engine_health_directory=tmp_path,
        engine_poll_seconds=0.01,
    )


async def test_without_a_database_the_engine_waits_and_can_be_stopped(
    settings: EngineSettings, caplog: pytest.LogCaptureFixture
) -> None:
    stopping = asyncio.Event()
    running = asyncio.create_task(run_engine(settings, stopping))
    await asyncio.sleep(1.5)
    assert not running.done()
    assert settings.engine_health_directory
    assert not is_healthy(settings.engine_health_directory)
    stopping.set()
    async with asyncio.timeout(2):  # Although the loops are in the middle of a pause.
        await running
    # Each role says it once, and not again for every attempt. The orchestrator needs PostgreSQL
    # first, and the worker needs Redis first, but also tells that it can't report.
    assert caplog.text.count("PostgreSQL did not answer") == 2
    assert caplog.text.count("Redis did not answer") == 1
    assert "hidden-password" not in caplog.text


async def test_what_was_loaded_at_the_start_is_not_looked_through_again(
    settings: EngineSettings,
) -> None:
    before = gc.get_freeze_count()
    running = asyncio.create_task(run_until_signal(settings))
    try:
        await asyncio.sleep(0.1)
        assert gc.get_freeze_count() > before + 10_000
        os.kill(os.getpid(), signal.SIGTERM)
        async with asyncio.timeout(5):
            await running
    finally:
        gc.unfreeze()
