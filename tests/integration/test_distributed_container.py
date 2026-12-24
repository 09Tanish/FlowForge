"""Compose with several workers and orchestrators: docker compose up --scale worker=4"""

import json
import subprocess
import time
from collections.abc import Iterator
from typing import Any

import pytest
from conftest import Stack
from containers import submit, wait
from engines import chain, fan_out

ACTIVE = "Became the active orchestrator"


@pytest.fixture(scope="module")
def scaled_stack(stack: Stack) -> Iterator[Stack]:
    stack.environment |= {"ENGINE_LEASE_SECONDS": "2", "ENGINE_HEARTBEAT_SECONDS": "1"}
    stack.query("TRUNCATE runs, workers CASCADE")
    stack.compose("up", "--build", "--wait", "--scale", "worker=3", "orchestrator", "worker")
    yield stack
    stack.compose("up", "--wait", "redis", "postgres", "api")
    stack.compose("rm", "--stop", "--force", "orchestrator", "worker")


def docker(*args: str) -> str:
    done = subprocess.run(["docker", *args], capture_output=True, text=True, check=True)
    return done.stdout.strip()


def containers(stack: Stack, service: str) -> dict[str, dict[str, Any]]:
    """What Docker knows about each container of a service, by the name that the worker reports."""
    ids = stack.compose("ps", "-aq", service).split()
    return {found["Config"]["Hostname"]: found for found in json.loads(docker("inspect", *ids))}


def online(stack: Stack) -> dict[str, str]:
    workers = stack.get("/operations").body["worker_list"]
    return {worker["name"]: worker["id"] for worker in workers if worker["state"] == "healthy"}


def wait_for_workers(stack: Stack, number: int) -> dict[str, str]:
    deadline = time.monotonic() + 30
    while len(found := online(stack)) != number:
        assert time.monotonic() < deadline, found
        time.sleep(0.1)
    return found


def lost(stack: Stack, run_id: str) -> int:
    query = f"SELECT count(*) FROM step_attempts WHERE run_id = '{run_id}' AND outcome = 'lost'"  # noqa: S608
    return int(stack.query(query))


def test_every_worker_is_a_container_of_its_own(scaled_stack: Stack) -> None:
    workers = wait_for_workers(scaled_stack, 3)
    found = containers(scaled_stack, "worker")
    assert workers.keys() == found.keys()
    assert len(set(workers.values())) == 3
    for container in [*found.values(), *containers(scaled_stack, "orchestrator").values()]:
        assert not container["HostConfig"]["PortBindings"]
        assert container["State"]["Health"]["Status"] == "healthy"
        assert container["Config"]["User"] == "flowforge"
    shown = scaled_stack.get("/operations").body
    assert shown["orchestrator_active"] is True
    assert shown["workers"]["capacity"] == 12


def test_they_share_the_work_and_few_connections(scaled_stack: Stack) -> None:
    run_id = submit(scaled_stack, fan_out(200))
    most = 0
    count = "SELECT count(*) FROM pg_stat_activity WHERE application_name = 'flowforge-worker'"
    while scaled_stack.get(f"/runs/{run_id}").body["state"] != "succeeded":
        most = max(most, int(scaled_stack.query(count)))
    wait(scaled_stack, run_id)
    assert most <= 3 * 7
    owners = f"SELECT count(DISTINCT lease_owner) FROM step_attempts WHERE run_id = '{run_id}'"  # noqa: S608
    assert scaled_stack.query(owners) == "3"


def test_one_worker_restarts_and_the_others_continue(scaled_stack: Stack) -> None:
    before = wait_for_workers(scaled_stack, 3)
    orchestrator = containers(scaled_stack, "orchestrator")
    run_id = submit(scaled_stack, chain(200))
    wait(scaled_stack, run_id, steps=20)
    chosen = next(iter(before))
    docker("restart", chosen)  # SIGTERM, and then the same container again.
    assert wait(scaled_stack, run_id)["step_counts"] == {"succeeded": 201}
    assert lost(scaled_stack, run_id) == 0
    after = wait_for_workers(scaled_stack, 3)
    assert after.keys() == before.keys()
    changed = {name for name in before if before[name] != after[name]}
    assert changed == {chosen}  # The same name, but another process with other leases.
    started = [c["State"]["StartedAt"] for c in orchestrator.values()]
    again = containers(scaled_stack, "orchestrator").values()
    assert [c["State"]["StartedAt"] for c in again] == started


def test_one_worker_is_killed(scaled_stack: Stack) -> None:
    before = wait_for_workers(scaled_stack, 3)
    run_id = submit(scaled_stack, chain(200))
    wait(scaled_stack, run_id, steps=20)
    chosen = next(iter(before))
    docker("kill", "--signal", "KILL", chosen)
    assert wait(scaled_stack, run_id)["step_counts"] == {"succeeded": 201}
    assert lost(scaled_stack, run_id) <= 1
    assert containers(scaled_stack, "worker")[chosen]["State"]["ExitCode"] == 137
    scaled_stack.compose("up", "--wait", "--scale", "worker=3", "worker")
    wait_for_workers(scaled_stack, 3)


def test_another_orchestrator_takes_over(scaled_stack: Stack) -> None:
    run_id = submit(scaled_stack, chain(400))
    wait(scaled_stack, run_id, steps=5)
    (first,) = containers(scaled_stack, "orchestrator")
    scaled_stack.compose(
        "up", "--wait", "--no-recreate", "--scale", "orchestrator=2", "--scale", "worker=3",
        "orchestrator", "worker",
    )  # fmt: skip
    (second,) = containers(scaled_stack, "orchestrator").keys() - {first}
    assert ACTIVE not in docker("logs", second)
    docker("kill", "--signal", "KILL", first)
    late = submit(scaled_stack, chain(2))
    assert wait(scaled_stack, late)["state"] == "succeeded"
    assert wait(scaled_stack, run_id)["step_counts"] == {"succeeded": 401}
    assert docker("logs", second).count(ACTIVE) == 1
    assert lost(scaled_stack, run_id) == 0


def test_they_stop_in_time_without_postgresql(scaled_stack: Stack) -> None:
    """The longest way to stop. After 20 seconds, Compose would end them with SIGKILL."""
    submit(scaled_stack, fan_out(300))
    scaled_stack.compose("kill", "postgres")
    time.sleep(1)
    begun = time.monotonic()
    scaled_stack.compose("stop", "orchestrator", "worker")
    assert time.monotonic() - begun < 20
    states = [c["State"] for c in containers(scaled_stack, "worker").values()]
    assert [state["ExitCode"] for state in states] == [0, 0, 0]
    scaled_stack.compose("up", "--wait", "postgres", "api")
