"""The engine as Compose runs it, with the default settings except for a shorter lease."""

import json
import time
from collections.abc import Iterator
from typing import Any
from uuid import uuid4

import pytest
from conftest import Stack
from engines import FINAL, chain


@pytest.fixture(scope="module")
def running_stack(stack: Stack) -> Iterator[Stack]:
    stack.environment["ENGINE_LEASE_SECONDS"] = "2"
    stack.query("TRUNCATE runs CASCADE")  # The other tests leave some, on purpose.
    stack.compose("up", "--build", "--wait", "engine")
    yield stack
    stack.compose("up", "--wait", "redis", "postgres", "api")
    stack.compose("rm", "--stop", "--force", "engine")


def submit(stack: Stack, length: int) -> str:
    workflow = stack.send("POST", "/workflows", chain(length)).body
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


def test_a_killed_engine_continues_after_a_restart(running_stack: Stack) -> None:
    run_id = submit(running_stack, 150)
    wait(running_stack, run_id, steps=20)
    running_stack.compose("kill", "-s", "KILL", "engine")
    stopped = running_stack.get(f"/runs/{run_id}").body
    assert stopped["state"] == "running"
    done = stopped["step_counts"]["succeeded"]
    assert 20 <= done < 151
    running_stack.compose("up", "--wait", "engine")
    finished = wait(running_stack, run_id)
    assert (finished["state"], finished["step_counts"]) == ("succeeded", {"succeeded": 151})
    accepted = f"SELECT count(*), count(DISTINCT node_id) FROM step_attempts WHERE run_id = '{run_id}' AND outcome = 'succeeded'"  # noqa: E501, S608
    assert running_stack.query(accepted) == "151|151"


def test_a_normal_stop_loses_nothing(running_stack: Stack) -> None:
    run_id = submit(running_stack, 60)
    wait(running_stack, run_id, steps=5)
    started = time.monotonic()
    running_stack.compose("stop", "engine")
    assert time.monotonic() - started < 15
    ((code, *_),) = [
        (line["ExitCode"], line)
        for line in map(
            json.loads, running_stack.compose("ps", "-a", "--format", "json", "engine").splitlines()
        )
    ]
    assert code == 0
    assert "running" not in running_stack.get(f"/runs/{run_id}").body["step_counts"]
    running_stack.compose("up", "--wait", "engine")
    assert wait(running_stack, run_id)["state"] == "succeeded"
    repeated = f"SELECT count(*) FROM step_attempts WHERE run_id = '{run_id}' AND attempt > 1"  # noqa: S608
    assert running_stack.query(repeated) == "0"


def test_without_redis_runs_wait_and_nothing_is_lost(running_stack: Stack) -> None:
    """In Phase 1 PostgreSQL handed out the steps, and Redis wasn't needed: decision 0009."""
    running_stack.compose("stop", "redis")
    try:
        run_id = submit(running_stack, 3)
        time.sleep(3)
        run = running_stack.get(f"/runs/{run_id}").body
        assert (run["state"], run["step_counts"]) == ("running", {"ready": 1, "pending": 3})
    finally:
        running_stack.compose("up", "--wait", "redis")
    assert wait(running_stack, run_id)["step_counts"] == {"succeeded": 4}
    repeated = f"SELECT count(*) FROM step_attempts WHERE run_id = '{run_id}' AND attempt > 1"  # noqa: S608
    assert running_stack.query(repeated) == "0"


def test_the_engine_reconnects_to_a_restarted_database(running_stack: Stack) -> None:
    run_id = submit(running_stack, 100)
    wait(running_stack, run_id, steps=10)
    running_stack.compose("restart", "postgres")
    running_stack.compose("up", "--wait", "postgres", "api", "engine")
    assert wait(running_stack, run_id)["state"] == "succeeded"


def test_an_idle_engine_asks_rarely(running_stack: Stack) -> None:
    count = "SELECT xact_commit + xact_rollback FROM pg_stat_database WHERE datname = 'flowforge'"
    time.sleep(2)
    before = int(running_stack.query(count))
    time.sleep(5)
    # Two loops with a few transactions, twice a second. Without a pause it would be thousands.
    assert int(running_stack.query(count)) - before < 100


def test_the_log_is_json_without_data(running_stack: Stack) -> None:
    lines = running_stack.compose("logs", "--no-log-prefix", "engine").splitlines()
    messages = {json.loads(line)["message"] for line in lines if line}
    assert {"Engine started", "Engine stopped", "Run started", "Run finished"} <= messages
    assert "Attempt lost" in messages or "Continuing an unfinished run" in messages
