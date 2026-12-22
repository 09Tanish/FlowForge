"""Failures outside a request, and dependencies that accept a connection but never answer."""

import asyncio
import json
import subprocess
import sys
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff
from redis.exceptions import TimeoutError as RedisTimeoutError

from flowforge_api.config import ApiSettings
from flowforge_api.redis import create_redis, ping_redis
from flowforge_shared.database import create_engine, ping_database
from flowforge_shared.logging import _is_ours, configure_logging

from .conftest import PASSWORD

ENVIRONMENT = {
    "POSTGRES_HOST": "127.0.0.1",
    "POSTGRES_PORT": "1",
    "POSTGRES_USER": "user",
    "POSTGRES_PASSWORD": PASSWORD,
    "POSTGRES_DB": "db",
    "REDIS_HOST": "127.0.0.1",
    "REDIS_PASSWORD": PASSWORD,
}

FAIL_AT_STARTUP = f"""
import uvicorn
from flowforge_api import main

def fail(settings):
    raise RuntimeError("{PASSWORD}")

main.create_redis = fail
uvicorn.run(main.create_app(), port=0, log_config=None)
"""


def run_and_fail(monkeypatch: pytest.MonkeyPatch, *args: str) -> list[dict[str, Any]]:
    """Run Python, expect it to fail, and return its output, which has to be safe JSON lines."""
    for name, value in ENVIRONMENT.items():
        monkeypatch.setenv(name, value)
    result = subprocess.run(
        [sys.executable, *args],
        cwd=Path(__file__).parents[1],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    output = result.stdout + result.stderr
    assert result.returncode != 0
    assert "Traceback" not in output
    assert PASSWORD not in output
    return [json.loads(line) for line in output.splitlines()]


def test_failed_startup_logs_only_safe_json(monkeypatch: pytest.MonkeyPatch) -> None:
    logs = run_and_fail(monkeypatch, "-c", FAIL_AT_STARTUP)
    (error,) = [entry["error"] for entry in logs if "error" in entry]
    assert error["type"] == "RuntimeError"
    assert any("main.py" in frame and "lifespan" in frame for frame in error["frames"])


def test_failed_migration_logs_only_safe_json(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("REDIS_HOST", "REDIS_PASSWORD"):
        monkeypatch.delitem(ENVIRONMENT, name)  # Migrations have no use for Redis settings.
    logs = run_and_fail(monkeypatch, "-m", "alembic", "upgrade", "head")
    (error,) = [entry["error"] for entry in logs if "error" in entry]
    assert error["type"] == "ConnectionRefusedError"
    assert any("env.py" in frame for frame in error["frames"])


async def test_library_errors_are_traced_to_our_code(
    app: FastAPI, client: AsyncClient, capsys: pytest.CaptureFixture[str]
) -> None:
    configure_logging()  # Point the log handler at the captured stdout.

    @app.get("/query")
    async def query() -> None:
        async with asyncio.TaskGroup() as group:
            group.create_task(ping_database(app.state.engine))

    assert (await client.get("/query")).status_code == 500
    logs = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    (error,) = [entry["error"] for entry in logs if "error" in entry]
    assert error["type"] == "ExceptionGroup"
    assert any("test_failures.py" in frame and "query" in frame for frame in error["frames"])
    (inner,) = error["errors"]
    assert inner["type"] == "ConnectionRefusedError"
    assert ["ping_database" in frame for frame in inner["frames"]] == [True]


def test_only_our_files_count_as_our_code() -> None:
    assert _is_ours(__file__)
    for library in (asyncio.__file__, pytest.__file__, "asyncpg/protocol/protocol.pyx", "<string>"):
        assert not _is_ours(library)


@pytest.mark.parametrize("dependency", ["database", "redis"])
async def test_readiness_does_not_wait_for_a_hung_dependency(
    dependency: str, client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def hang(_: object) -> None:
        await asyncio.sleep(60)

    monkeypatch.setattr(f"flowforge_api.health.ping_{dependency}", hang)
    async with asyncio.timeout(5):
        assert (await client.get("/api/v1/ready")).status_code == 503


@pytest.fixture
async def silent_port() -> AsyncIterator[int]:
    """A server that accepts connections and never says anything."""

    async def ignore(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await reader.read()
        writer.close()

    server = await asyncio.start_server(ignore, "127.0.0.1", 0)
    yield server.sockets[0].getsockname()[1]
    server.close()


async def test_connections_to_a_silent_server_time_out(
    settings: ApiSettings, silent_port: int
) -> None:
    silent = settings.model_copy(update={"postgres_port": silent_port, "redis_port": silent_port})
    engine = create_engine(silent)
    async with asyncio.timeout(5), create_redis(silent) as redis:
        with pytest.raises(TimeoutError):
            await ping_database(engine)
        redis.set_retry(Retry(NoBackoff(), 0))  # One attempt: the default is ten retries.
        with pytest.raises(RedisTimeoutError):
            await ping_redis(redis)
    await engine.dispose()


async def test_shutdown_is_bounded_and_closes_everything(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    configure_logging()
    closed: list[str] = []

    async def fail(_: object) -> None:
        closed.append("redis")
        raise ConnectionError(PASSWORD)

    async def hang(_: object) -> None:
        closed.append("postgres")
        await asyncio.sleep(60)

    monkeypatch.setattr("redis.asyncio.Redis.aclose", fail)
    monkeypatch.setattr("sqlalchemy.ext.asyncio.AsyncEngine.dispose", hang)
    started = time.monotonic()
    async with asyncio.timeout(5), app.router.lifespan_context(app):
        pass
    assert time.monotonic() - started < 2
    assert sorted(closed) == ["postgres", "redis"]
    logs = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    failed = {entry["dependency"]: entry["error"]["type"] for entry in logs if "error" in entry}
    assert failed == {"redis": "ConnectionError", "postgres": "TimeoutError"}
    assert logs[-1]["message"] == "API stopped"
