import json
import time

import pytest
from conftest import PASSWORD, Response, Stack

READY = {"status": "ready", "checks": {"postgres": "ok", "redis": "ok"}}


def wait_for_status(stack: Stack, status: int, seconds: float = 30) -> Response:
    deadline = time.monotonic() + seconds
    while (response := stack.get("/ready")).status != status:
        assert time.monotonic() < deadline, f"still {response} after {seconds}s"
        time.sleep(0.5)
    return response


def test_stack_is_healthy_and_ready(stack: Stack) -> None:
    assert stack.get("/health").status == 200
    assert stack.get("/ready") == Response(200, READY)


@pytest.mark.parametrize("dependency", ["postgres", "redis"])
def test_readiness_fails_and_recovers_with_each_dependency(stack: Stack, dependency: str) -> None:
    stack.compose("stop", dependency)
    try:
        failed = stack.get("/ready")
        assert failed.status == 503
        assert failed.body["checks"] == {**READY["checks"], dependency: "unavailable"}  # type: ignore[dict-item]
        assert stack.get("/health").status == 200
    finally:
        stack.compose("up", "--wait", "--no-recreate", "--no-deps", dependency)
    # The same API process has to reconnect by itself.
    assert wait_for_status(stack, 200).body == READY


def test_api_runs_as_an_unprivileged_user(stack: Stack) -> None:
    assert stack.compose("exec", "-T", "api", "id", "-u").strip() == "10001"


def test_api_stops_gracefully_and_logs_only_safe_json(stack: Stack) -> None:
    stack.compose("stop", "api")
    lines = stack.compose("logs", "--no-log-prefix", "api").splitlines()
    messages = [json.loads(line)["message"] for line in lines]
    assert "API stopped, connections closed" in messages
    assert not any(PASSWORD in line or "Traceback" in line for line in lines)
    state = json.loads(stack.compose("ps", "--all", "--format", "json", "api"))
    assert state["ExitCode"] == 0
