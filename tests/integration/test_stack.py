import json
import time
from typing import Any

import pytest
from conftest import PASSWORD, PROJECT, Response, Stack

READY: dict[str, Any] = {"status": "ready", "checks": {"postgres": "ok", "redis": "ok"}}


def exit_code(stack: Stack) -> int:
    state = json.loads(stack.compose("ps", "--all", "--format", "json", "api"))
    return int(state["ExitCode"])


def test_stack_is_healthy_and_ready(stack: Stack) -> None:
    assert stack.get("/health").status == 200
    assert stack.get("/ready") == Response(200, READY)


@pytest.mark.parametrize("dependency", ["postgres", "redis"])
def test_readiness_fails_and_recovers_with_each_dependency(stack: Stack, dependency: str) -> None:
    stack.compose("stop", dependency)
    try:
        failed = stack.get("/ready")
        assert failed.status == 503
        assert failed.body["checks"] == {**READY["checks"], dependency: "unavailable"}
        assert stack.get("/health").status == 200
    finally:
        stack.compose("up", "--wait", "--no-recreate", "--no-deps", dependency)
    # The same API process has to reconnect by itself, on its first attempt.
    assert stack.get("/ready") == Response(200, READY)


def test_a_restart_between_requests_goes_unnoticed(stack: Stack) -> None:
    assert stack.get("/ready").status == 200
    stack.compose("restart", "postgres", "redis")
    stack.compose("up", "--wait", "--no-recreate", "--no-deps", "postgres", "redis")
    assert stack.get("/ready") == Response(200, READY)


@pytest.mark.parametrize("dependency", ["postgres", "redis"])
def test_readiness_is_bounded_while_a_dependency_hangs(stack: Stack, dependency: str) -> None:
    assert stack.get("/ready").status == 200  # Leaves an open connection in the pool.
    stack.compose("pause", dependency)
    try:
        started = time.monotonic()
        hung = stack.get("/ready")
        # The limit is 2 seconds, and dropping a hung connection can take another 2.
        assert time.monotonic() - started < 6
        assert hung == Response(
            503, {"status": "not_ready", "checks": {**READY["checks"], dependency: "unavailable"}}
        )
        assert stack.get("/health").status == 200
    finally:
        stack.compose("unpause", dependency)
    assert stack.get("/ready") == Response(200, READY)


def test_api_stops_cleanly_while_postgres_hangs(stack: Stack) -> None:
    assert stack.get("/ready").status == 200
    stack.compose("pause", "postgres")
    try:
        stack.compose("stop", "api")
        assert exit_code(stack) == 0
    finally:
        stack.compose("unpause", "postgres")
        stack.compose("up", "--wait", "--no-recreate", "--no-deps", "api")
    assert stack.get("/ready") == Response(200, READY)


def test_the_image_belongs_to_this_project_only(stack: Stack) -> None:
    # A shared name would replace the image behind a developer's running stack.
    images = stack.compose("config", "--images").splitlines()
    assert f"{PROJECT}-api" in images
    assert "flowforge-api" not in images


def test_api_runs_as_an_unprivileged_user(stack: Stack) -> None:
    assert stack.compose("exec", "-T", "api", "id", "-u").strip() == "10001"


def test_api_stops_gracefully_and_logs_only_safe_json(stack: Stack) -> None:
    stack.compose("stop", "api")
    try:
        lines = stack.compose("logs", "--no-log-prefix", "api").splitlines()
        code = exit_code(stack)
    finally:
        stack.compose("up", "--wait", "--no-recreate", "--no-deps", "api")
    messages = [json.loads(line)["message"] for line in lines]
    assert messages[-1] == "Finished server process [1]"
    assert "API stopped" in messages
    assert not any(PASSWORD in line or "Traceback" in line for line in lines)
    assert code == 0
