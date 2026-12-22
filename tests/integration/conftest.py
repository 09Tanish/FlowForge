"""Runs the real stack as a separate Compose project with its own ports and volumes."""

import json
import os
import subprocess
import urllib.error
import urllib.request
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncEngine

from flowforge_api.config import ApiSettings
from flowforge_api.main import create_app
from flowforge_shared.database import create_engine

ROOT = Path(__file__).resolve().parents[2]
PASSWORD = "integration:p@ss/word"  # URL-special characters, to prove they are escaped.
ENVIRONMENT = {
    "ENVIRONMENT": "test",
    "API_PORT": "18000",
    "POSTGRES_HOST": "127.0.0.1",
    "POSTGRES_PORT": "15433",
    "POSTGRES_USER": "flowforge",
    "POSTGRES_PASSWORD": PASSWORD,
    "POSTGRES_DB": "flowforge",
    "REDIS_HOST": "127.0.0.1",
    "REDIS_PORT": "16380",
    "REDIS_PASSWORD": PASSWORD,
}


@dataclass(frozen=True)
class Response:
    status: int
    body: Any


class Stack:
    def __init__(self) -> None:
        self.environment = {**os.environ, **ENVIRONMENT}

    def compose(self, *args: str) -> str:
        command = ["docker", "compose", "-p", "flowforge-test", "--env-file", ".env.example"]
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
def stack() -> Iterator[Stack]:
    running = Stack()
    running.compose("down", "--volumes")
    try:
        running.compose("up", "--build", "--wait", "api")
        yield running
    finally:
        running.compose("down", "--volumes")


@pytest.fixture
def settings(stack: Stack, monkeypatch: pytest.MonkeyPatch) -> ApiSettings:
    for name, value in stack.environment.items():
        monkeypatch.setenv(name, value)
    return ApiSettings()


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
