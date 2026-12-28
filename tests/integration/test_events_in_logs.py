"""What the logs say about runs: every line has a fixed name, and none has any data."""

import json
import logging
from typing import Any

import pytest
from engines import Parts, Runs, chain, expire, node, play, running, workflow
from helpers import create, key, publish
from nodes import Outside, call

from flowforge_engine.config import EngineSettings
from flowforge_engine.handlers import BUILTIN_HANDLERS
from flowforge_shared.logging import JsonFormatter

pytestmark = pytest.mark.usefixtures("nothing_remains", "retries_enabled")

SECRET = "sk-synthetic-0123456789"


class Lines(logging.Handler):
    """Every line as the products write it, at the moment when it is written."""

    def __init__(self) -> None:
        super().__init__()
        self.setFormatter(JsonFormatter())
        self.text: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        if record.name.startswith("flowforge"):
            self.text.append(self.format(record))

    def of(self, event: str) -> list[dict[str, Any]]:
        entries = [json.loads(line) for line in self.text]
        return [entry for entry in entries if entry.get("event") == event]


@pytest.fixture
def lines() -> Any:
    handler, root = Lines(), logging.getLogger("flowforge_engine")
    before = root.level
    root.setLevel(logging.DEBUG)
    logging.getLogger().addHandler(handler)
    yield handler
    logging.getLogger().removeHandler(handler)
    root.setLevel(before)


@pytest.fixture
def parts(runs: Runs, engine_settings: EngineSettings, outside: Outside) -> Parts:
    return Parts(runs.database, engine_settings, {**BUILTIN_HANDLERS, **outside.handlers()})


async def test_a_request_can_be_followed_to_the_end_of_its_run(
    runs: Runs, parts: Parts, lines: Lines
) -> None:
    created = await create(runs.api, chain(2))
    version = await publish(runs.api, created)
    response = await runs.api.post(
        f"/workflows/{created['id']}/runs", json={}, headers=key() | {"X-Request-ID": "mine-1"}
    )
    run_id = response.json()["id"]
    await play(runs, parts, run_id)

    (published,) = lines.of("workflow_published")
    assert (published["workflow_id"], published["version"]) == (created["id"], version["version"])
    assert (published["steps"], "request_id" in published) == (3, True)
    (start,) = lines.of("run_created")
    assert (start["run_id"], start["request_id"]) == (run_id, "mine-1")
    (started,), (finished,) = lines.of("run_started"), lines.of("run_finished")
    assert (started["run_id"], started["steps"]) == (run_id, 3)
    assert started["queue_ms"] >= 0
    assert (finished["run_id"], finished["state"], finished["code"]) == (run_id, "succeeded", None)
    assert finished["duration_ms"] >= 0
    steps = lines.of("step_finished")
    assert [(s["node_id"], s["outcome"]) for s in steps] == [
        ("start", "succeeded"),
        ("s00000", "succeeded"),
        ("s00001", "succeeded"),
    ]
    assert {"claim_ms", "load_ms", "execute_ms", "save_ms"} <= steps[0].keys()


async def test_the_same_request_again_creates_and_logs_nothing(runs: Runs, lines: Lines) -> None:
    workflow_id = (await runs.read(await runs.submit(chain(1))))["workflow_id"]
    headers = key()
    for _ in range(2):
        await runs.api.post(f"/workflows/{workflow_id}/runs", json={}, headers=headers)
    assert len(lines.of("run_created")) == 2  # The one before, and one of these two.


async def test_a_cancelled_run_names_the_request(runs: Runs, lines: Lines) -> None:
    run_id = await runs.submit(chain(1))
    url = f"/runs/{run_id}/cancel"
    await runs.api.post(url, headers={"X-Request-ID": "stop-1"})
    await runs.api.post(url, headers={"X-Request-ID": "stop-2"})
    (finished,) = lines.of("run_finished")
    assert (finished["state"], finished["request_id"]) == ("cancelled", "stop-1")
    assert finished["duration_ms"] is None, "it never started, which isn't the same as zero"


async def test_only_slow_steps_are_shown_without_debug(
    runs: Runs, parts: Parts, lines: Lines
) -> None:
    body = workflow(call("quick"), call("slow", seconds=1), edges=["start quick", "quick slow"])
    await play(runs, parts, await runs.submit(body))
    shown = [entry["node_id"] for entry in lines.of("step_finished") if entry["level"] == "INFO"]
    assert shown == ["slow"]


async def test_no_event_has_any_data(
    runs: Runs, engine_settings: EngineSettings, outside: Outside, lines: Lines
) -> None:
    """A secret in every place where a user can write one."""
    body = workflow(
        node("kept", "constant", value=SECRET),
        call("call", "service_failed", max_retries=1),
        call("bad", "authentication_failed"),
        call("broken", "break"),
        edges=["start kept", "kept call", "call bad", "call broken"],
    )
    for entry in body["nodes"]:
        entry["name"] = SECRET
    body["name"] = SECRET
    handlers = {**BUILTIN_HANDLERS, **outside.handlers()}
    parts = Parts(runs.database, engine_settings, handlers)
    lost = await runs.submit(chain(1), {"token": SECRET})
    await parts.orchestrator.start_next_run()
    await parts.claim()
    await expire(runs)
    await parts.orchestrator.end_next_lost_attempt()
    run_id = await runs.submit(body, {"token": SECRET})
    assert await play(runs, parts, run_id) == "failed"
    again = await runs.api.post(f"/runs/{run_id}/recovery", json={"confirm": ["broken"]})
    await runs.api.post(f"/runs/{again.json().get('id', lost)}/cancel")
    last = await runs.submit(chain(1), {"token": SECRET})
    async with running(engine_settings, handlers):
        await runs.finish(last)

        async def is_registered() -> bool:
            return bool(lines.of("worker_registered"))

        await runs.wait(is_registered)

    names = {json.loads(line).get("event") for line in lines.text}
    assert {
        "attempt_lost",
        "claim_accepted",
        "leader_lost",
        "leader_taken",
        "message_sent",
        "process_started",
        "process_stopped",
        "retry_due",
        "retry_scheduled",
        "run_created",
        "run_finished",
        "run_started",
        "step_finished",
        "worker_registered",
        "workflow_published",
    } <= names
    assert [line for line in lines.text if SECRET in line] == []
    assert lines.of("attempt_lost")[0]["overdue_ms"] >= 1000
