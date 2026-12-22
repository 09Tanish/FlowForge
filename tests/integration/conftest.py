"""Runs the real stack as a separate Compose project with its own ports and volumes."""

import json
import os
import subprocess
import urllib.error
import urllib.request
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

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

    def get(self, path: str) -> Response:
        url = f"http://127.0.0.1:{ENVIRONMENT['API_PORT']}/api/v1{path}"
        try:
            with urllib.request.urlopen(url, timeout=10) as reply:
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
