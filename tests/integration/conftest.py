"""Runs the real stack as a separate Compose project with its own ports and volumes."""

import json
import os
import subprocess
import time
import urllib.error
import urllib.request
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from engines import Runs
from httpx import ASGITransport, AsyncClient
from nodes import TYPES, Outside
from outages import Gate, OwnRedis
from processes import STARTED, Cluster
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from flowforge_api.config import ApiSettings
from flowforge_api.main import create_app
from flowforge_core.builtin import BUILTIN_TYPES
from flowforge_core.contracts import NodeRegistry
from flowforge_engine.config import EngineSettings
from flowforge_shared.database import create_engine

ROOT = Path(__file__).resolve().parents[2]
PASSWORD = "integration:p@ss/word"  # URL-special characters, to prove they are escaped.
# A different slot lets a second execution of the tests work at the same time.
SLOT = int(os.environ.get("TEST_SLOT", "0"))
PROJECT = f"flowforge-test{SLOT or ''}"
ENVIRONMENT = {
    "ENVIRONMENT": "test",
    "API_PORT": str(18000 + SLOT),
    "POSTGRES_HOST": "127.0.0.1",
    "POSTGRES_PORT": str(15433 + SLOT),
    "POSTGRES_USER": "flowforge",
    "POSTGRES_PASSWORD": PASSWORD,
    "POSTGRES_DB": "flowforge",
    "REDIS_HOST": "127.0.0.1",
    "REDIS_PORT": str(16380 + SLOT),
    "REDIS_PASSWORD": PASSWORD,
    # Only test_sign_in.py signs in. The other tests are about something else.
    "API_AUTH_ENABLED": "false",
}


@dataclass(frozen=True)
class Response:
    status: int
    body: Any


class Stack:
    def __init__(self, project: str = PROJECT, **changes: str) -> None:
        self.project = project
        self.environment = {**os.environ, **ENVIRONMENT, **changes}

    def compose(self, *args: str) -> str:
        command = ["docker", "compose", "-p", self.project, "--env-file", ".env.example"]
        result = subprocess.run(
            [*command, *args],
            cwd=ROOT,
            env=self.environment,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        assert result.returncode == 0, f"{args} failed:\n{result.stdout}\n{result.stderr}"
        return result.stdout

    def query(self, sql: str, database: str = "flowforge") -> str:
        psql = ("exec", "-T", "postgres", "psql", "-U", "flowforge", "-d", database, "-tAc")
        return self.compose(*psql, sql).strip()

    def get(self, path: str) -> Response:
        return self.send("GET", path)

    def send(self, method: str, path: str, body: object = None, **headers: str) -> Response:
        """Call the API in its container. Header names use _ instead of -."""
        request = urllib.request.Request(
            f"http://127.0.0.1:{ENVIRONMENT['API_PORT']}/api/v1{path}",
            method=method,
            data=None if body is None else json.dumps(body).encode(),
            headers={"Content-Type": "application/json"}
            | {name.replace("_", "-"): value for name, value in headers.items()},
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as reply:  # noqa: S310 - fixed address
                return Response(reply.status, json.load(reply))
        except urllib.error.HTTPError as error:
            with error:
                return Response(error.code, json.load(error))


@pytest.fixture(scope="session")
def stack(request: pytest.FixtureRequest) -> Iterator[Stack]:
    running = Stack()
    running.compose("down", "--volumes")
    try:
        running.compose("up", "--build", "--wait", "api")
        yield running
    finally:
        if request.session.testsfailed:
            # The containers are about to be removed, and CI keeps this folder.
            logs = ROOT / "test-results"
            logs.mkdir(exist_ok=True)
            (logs / f"{PROJECT}.log").write_text(running.compose("logs", "--no-color"))
        running.compose("down", "--volumes")


@pytest.fixture
def settings(stack: Stack, monkeypatch: pytest.MonkeyPatch) -> ApiSettings:
    # A stream of its own, so that no test receives the messages of another one.
    monkeypatch.setitem(stack.environment, "ENGINE_STREAM", f"test:{uuid4().hex}")
    for name, value in stack.environment.items():
        monkeypatch.setenv(name, value)
    return ApiSettings()


@pytest.fixture
def retries_enabled(stack: Stack, monkeypatch: pytest.MonkeyPatch) -> None:
    """Open the switch, and let this process and those of a cluster know the nodes of the tests.

    It has to come before the other fixtures: `usefixtures`.
    """
    monkeypatch.setitem(stack.environment, "API_RETRIES_ENABLED", "true")
    monkeypatch.setitem(stack.environment, "WITH_TEST_NODES", "yes")
    known = [BUILTIN_TYPES.latest(name) for name in BUILTIN_TYPES.names]
    types = NodeRegistry([*known, *TYPES])
    for module in ("flowforge_api.workflows", "flowforge_api.runs", "flowforge_engine.storage"):
        monkeypatch.setattr(f"{module}.BUILTIN_TYPES", types)
    for module in ("engines", "losses"):
        monkeypatch.setattr(f"{module}.BUILTIN_TYPES", types)


@pytest.fixture
async def api(settings: ApiSettings) -> AsyncIterator[AsyncClient]:
    """The API in this process, with the real database, so that tests can interfere with it."""
    app = create_app(settings)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test/api/v1") as http,
    ):
        yield http


@pytest.fixture
async def engine(settings: ApiSettings) -> AsyncIterator[AsyncEngine]:
    created = create_engine(settings)
    yield created
    await created.dispose()


@pytest.fixture(scope="session")
def engine_database(stack: Stack) -> str:
    """A database of its own, so that an engine doesn't execute the runs of the other tests."""
    stack.query("CREATE DATABASE engine_test")
    subprocess.run(
        ["alembic", "upgrade", "head"],
        cwd=ROOT / "apps" / "api",
        env={**stack.environment, "POSTGRES_DB": "engine_test"},
        capture_output=True,
        check=True,
    )
    return "engine_test"


@pytest.fixture
def nothing_remains(stack: Stack, engine_database: str) -> Iterator[None]:
    """After the test, every connection has ended, and PostgreSQL has never resolved a deadlock.

    It has to come before the other fixtures, so that it is the last one to end: `usefixtures`.
    """
    deadlocks = f"SELECT deadlocks FROM pg_stat_database WHERE datname = '{engine_database}'"  # noqa: S608
    connected = f"SELECT count(*) FROM pg_stat_activity WHERE datname = '{engine_database}'"  # noqa: S608
    before = stack.query(deadlocks)
    yield
    latest = time.monotonic() + 15
    while (remaining := stack.query(connected)) != "0":
        assert time.monotonic() < latest, f"{remaining} connections are left"
        time.sleep(0.1)
    assert stack.query(deadlocks) == before, "a deadlock"


@pytest.fixture
def engine_settings(settings: ApiSettings, engine_database: str) -> EngineSettings:
    """Impatient, so that the tests are quick."""
    return EngineSettings(
        postgres_db=engine_database,
        engine_poll_seconds=0.02,
        engine_lease_seconds=1,
        engine_step_timeout_seconds=5,
        engine_reconcile_seconds=1,
        engine_redelivery_seconds=0.5,
        engine_heartbeat_seconds=0.2,
        engine_leader_seconds=1,
    )


@pytest.fixture(scope="session")
def redis_server() -> Iterator[OwnRedis]:
    """A Redis of its own that may be stopped and emptied. It keeps nothing after a restart."""
    server = OwnRedis(f"{PROJECT}-disposable", 17380 + SLOT, PASSWORD)
    server.create()
    yield server
    server.remove()


@pytest.fixture
async def own_redis(redis_server: OwnRedis) -> AsyncIterator[OwnRedis]:
    redis_server.start()
    yield redis_server
    await redis_server.disconnect()


@pytest.fixture
async def redis_gate(own_redis: OwnRedis) -> AsyncIterator[Gate]:
    async with Gate(own_redis.port) as gate:
        yield gate


@pytest.fixture
async def postgres_gate(stack: Stack) -> AsyncIterator[Gate]:
    async with Gate(int(stack.environment["POSTGRES_PORT"])) as gate:
        yield gate


@pytest.fixture
def gated_settings(
    engine_settings: EngineSettings, redis_gate: Gate, postgres_gate: Gate
) -> EngineSettings:
    """The engine reaches Redis and PostgreSQL only through gates. The tests go around them."""
    return engine_settings.model_copy(
        update={
            "redis_port": redis_gate.port,
            "postgres_port": postgres_gate.port,
            "dependency_timeout_seconds": 0.5,
            "database_timeout_seconds": 1.0,
        }
    )


@pytest.fixture
async def runs(settings: ApiSettings, engine_database: str) -> AsyncIterator[Runs]:
    """The API with the database of the engine, which starts without any runs."""
    app = create_app(settings.model_copy(update={"postgres_db": engine_database}))
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test/api/v1") as http,
    ):
        async with app.state.engine.begin() as connection:
            await connection.execute(text("TRUNCATE runs, workers CASCADE"))
        yield Runs(http, app.state.engine)


@pytest.fixture
async def log(tmp_path: Path) -> AsyncIterator[Path]:
    """Where the engine process notes each execution of a node."""
    path = tmp_path / "executions"
    path.touch()
    yield path
    # A remaining engine would execute the runs of the next tests.
    while STARTED:
        process = STARTED.pop()
        if process.returncode is None:
            process.kill()
            await process.wait()


@pytest.fixture
def outside(log: Path) -> Outside:
    """What the nodes of the tests did, also those in processes of their own."""
    return Outside(log.with_name("outside"))


@pytest.fixture
def cluster(stack: Stack, log: Path, runs: Runs) -> Cluster:
    """Starts processes of the engine. They work on the database of `runs`, which is empty."""
    assert runs
    return Cluster(stack, log)
