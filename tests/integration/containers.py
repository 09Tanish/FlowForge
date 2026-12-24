"""Runs that are executed by the containers of the engine, through the API in its container."""

import time
from typing import Any
from uuid import uuid4

from conftest import Stack
from engines import FINAL


def submit(stack: Stack, body: dict[str, Any]) -> str:
    workflow = stack.send("POST", "/workflows", body).body
    path = f"/workflows/{workflow['id']}"
    assert stack.send("POST", f"{path}/publish", If_Match='"1"').status == 201
    run = stack.send("POST", f"{path}/runs", {"input": {"n": 1}}, Idempotency_Key=str(uuid4()))
    assert run.status == 201
    return str(run.body["id"])


def wait(stack: Stack, run_id: str, *, steps: int = 0, seconds: float = 60) -> dict[str, Any]:
    """Wait for the end of the run, or for a number of succeeded steps."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        run = stack.get(f"/runs/{run_id}").body
        if run["state"] in FINAL or (steps and run["step_counts"].get("succeeded", 0) >= steps):
            return dict(run)
        time.sleep(0.1)
    raise TimeoutError(run)
