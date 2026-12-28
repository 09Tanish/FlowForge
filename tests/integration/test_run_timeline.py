"""GET /runs/{id}/timeline with a real PostgreSQL. The tests let time pass by moving what is saved.

The last part asks for each known reason why a run is slow, and the timeline has to name it.
"""

import asyncio
import json
from typing import Any
from uuid import UUID, uuid4

import pytest
from engines import (
    Parts,
    Runs,
    chain,
    expire,
    fan_out,
    node,
    play,
    running,
    using,
    workflow,
)
from helpers import key, pages
from nodes import Outside, call

from flowforge_engine.config import EngineSettings
from flowforge_engine.handlers import BUILTIN_HANDLERS

pytestmark = pytest.mark.usefixtures("nothing_remains", "retries_enabled")

TIMES = {
    "runs": ("id", "created_at", "started_at", "finished_at", "deadline_at", "claimed_at"),
    "steps": ("run_id", "ready_at", "dispatched_at", "retry_at"),
    "step_attempts": ("run_id", "started_at", "finished_at", "lease_expires_at"),
    "run_events": ("run_id", "occurred_at"),
}


@pytest.fixture
def parts(runs: Runs, engine_settings: EngineSettings, outside: Outside) -> Parts:
    settings = engine_settings.model_copy(update={"engine_lease_seconds": 60})
    return Parts(runs.database, settings, {**BUILTIN_HANDLERS, **outside.handlers()})


async def wait(runs: Runs, run_id: str, seconds: float) -> None:
    """Let this time pass for a run, by making everything of it that much older."""
    for table, (identity, *columns) in TIMES.items():
        older = ", ".join(f"{c} = {c} - make_interval(secs => :s)" for c in columns)
        query = f"UPDATE {table} SET {older} WHERE {identity} = :id"  # noqa: S608
        await runs.rows(query, id=UUID(run_id), s=seconds)


async def timeline(runs: Runs, run_id: str, **query: Any) -> dict[str, Any]:
    response = await runs.api.get(f"/runs/{run_id}/timeline", params=query)
    assert response.status_code == 200, response.text
    shown = dict(response.json())
    assert abs(sum(shown["phases"].values()) - shown["elapsed_ms"]) <= 6, "a moment is missing"
    return shown


def tries(shown: dict[str, Any]) -> list[tuple[Any, ...]]:
    return [(i["node_id"], i["attempt"], i["phase"], i["outcome"]) for i in shown["items"]]


async def test_a_pending_run_has_no_entries(runs: Runs) -> None:
    run_id = await runs.submit(chain(2))
    await wait(runs, run_id, 30)
    shown = await timeline(runs, run_id)
    assert (shown["state"], shown["started_at"], shown["items"]) == ("pending", None, [])
    assert shown["main_phase"] == "place"
    assert 30_000 <= shown["phases"]["place"] < 40_000


async def test_a_run_in_progress_shows_what_is_known_so_far(runs: Runs, parts: Parts) -> None:
    run_id = await runs.submit(workflow(node("a"), node("b"), edges=["start a", "start b"]))
    await parts.orchestrator.start_next_run()
    await parts.complete("start")
    claim = await parts.claim()
    await wait(runs, run_id, 20)
    shown = await timeline(runs, run_id)
    assert tries(shown) == [
        ("start", 1, "finished", "succeeded"),
        ("a", 1, "executing", None),
        ("b", 1, "waiting_for_worker", None),
    ]
    _, a, b = shown["items"]
    assert (a["finished_at"], a["retry_ms"], a["worker"]) == (None, None, str(parts.worker.owner))
    assert 20_000 <= a["executing_ms"] < 30_000
    assert (b["started_at"], b["executing_ms"], b["dispatched_at"]) == (None, None, None)
    assert 20_000 <= b["queue_ms"] < 30_000
    assert shown["main_phase"] == "executing"
    await parts.worker._handle(claim)
    await parts.complete("b")
    done = await timeline(runs, run_id)
    assert done["state"] == "succeeded"
    assert {item["phase"] for item in done["items"]} == {"finished"}
    assert done["slowest"][0]["node_id"] == "a"
    # Nothing grows after the end.
    assert (await timeline(runs, run_id))["elapsed_ms"] == done["elapsed_ms"]


async def test_a_real_engine_leaves_a_complete_timeline(
    runs: Runs, engine_settings: EngineSettings
) -> None:
    run_id = await runs.submit(chain(5))
    async with running(engine_settings):
        await runs.finish(run_id)
    shown = await timeline(runs, run_id)
    assert (shown["attempts"], shown["retries"], shown["lost_attempts"]) == (6, 0, 0)
    for item in shown["items"]:
        times = [item[name] for name in ("ready_at", "started_at", "finished_at")]
        assert None not in times
        assert times == sorted(times)
        # Saved right after sending, unless a worker was quicker and has claimed the step already.
        assert item["dispatched_at"] is None or item["dispatched_at"] >= item["ready_at"]
    assert [item["node_id"] for item in shown["items"][1:]] == [f"s{n:05}" for n in range(5)]


async def test_a_retry_with_the_waits_between_the_attempts(runs: Runs, parts: Parts) -> None:
    body = workflow(call("call", "service_failed", max_retries=1), edges=["start call"])
    run_id = await runs.submit(body)
    await parts.orchestrator.start_next_run()
    await parts.complete("start", "call")
    await wait(runs, run_id, 40)
    # Its time has passed and nobody has noticed: as if the orchestrator were away.
    waiting = (await timeline(runs, run_id))["items"][-1]
    assert (waiting["phase"], waiting["outcome"]) == ("waiting_for_retry", "retry_scheduled")
    assert (waiting["error_code"], waiting["retry_at"] is None) == ("service_failed", False)
    assert 40_000 <= waiting["retry_ms"] < 50_000
    assert await play(runs, parts, run_id) == "succeeded"
    shown = await timeline(runs, run_id)
    assert (shown["main_phase"], shown["retries"]) == ("retry", 1)
    _, first, second = shown["items"]
    # The row of the step is about the second attempt, so nobody knows the first one's wait.
    assert (first["ready_at"], first["queue_ms"], first["dispatched_at"]) == (None, None, None)
    assert first["retry_ms"] >= waiting["retry_ms"]
    assert second["ready_at"]
    assert second["queue_ms"] is not None


async def test_a_lost_attempt(runs: Runs, parts: Parts) -> None:
    run_id = await runs.submit(chain(1))
    await parts.orchestrator.start_next_run()
    await parts.complete("start")
    await parts.claim()  # And then its worker dies.
    await wait(runs, run_id, 30)
    await expire(runs)
    assert await parts.orchestrator.end_next_lost_attempt()
    assert await play(runs, parts, run_id) == "succeeded"
    shown = await timeline(runs, run_id)
    assert tries(shown)[1:] == [
        ("s00000", 1, "finished", "lost"),
        ("s00000", 2, "finished", "succeeded"),
    ]
    assert (shown["main_phase"], shown["lost_attempts"]) == ("lost", 1)
    assert 30_000 <= shown["phases"]["lost"] < 40_000
    assert shown["items"][1]["error_code"] == "lease_lost"
    assert shown["items"][2]["queue_ms"] is not None


async def test_a_cancelled_run(runs: Runs, parts: Parts) -> None:
    run_id = await runs.submit(workflow(node("a"), node("b"), edges=["start a", "start b"]))
    await parts.orchestrator.start_next_run()
    await parts.complete("start")
    await parts.claim()
    assert (await runs.api.post(f"/runs/{run_id}/cancel")).status_code == 200
    await wait(runs, run_id, 60)
    shown = await timeline(runs, run_id)
    assert tries(shown)[1:] == [("a", 1, "finished", "cancelled")]  # And b never began.
    assert shown["elapsed_ms"] < 30_000, "it goes on after the end"


async def test_a_recovery_run_shows_only_what_it_did_itself(runs: Runs, parts: Parts) -> None:
    body = workflow(
        call("one"), call("two", "authentication_failed"), edges=["start one", "one two"]
    )
    failed = await runs.submit(body)
    assert await play(runs, parts, failed) == "failed"
    assert (await timeline(runs, failed))["items"][-1]["error_code"] == "authentication_failed"
    response = await runs.api.post(f"/runs/{failed}/recovery", json={})
    assert response.status_code == 201, response.text
    continued = response.json()["id"]
    assert await play(runs, parts, continued) == "succeeded"
    assert tries(await timeline(runs, continued)) == [("two", 1, "finished", "succeeded")]


async def test_what_can_not_be_found_or_read(runs: Runs) -> None:
    assert (await runs.api.get(f"/runs/{uuid4()}/timeline")).status_code == 404
    assert (await runs.api.get("/runs/not-an-id/timeline")).status_code == 422
    run_id = await runs.submit(chain(1))
    for bad in ({"cursor": "x"}, {"limit": 0}, {"limit": 101}):
        response = await runs.api.get(f"/runs/{run_id}/timeline", params=bad)
        assert response.status_code == 422, bad


async def test_pages_in_the_order_in_which_the_attempts_started(runs: Runs, parts: Parts) -> None:
    run_id = await runs.submit(fan_out(12))
    await parts.orchestrator.start_next_run()
    await parts.complete("start")
    for _ in range(5):
        await parts.claim()
    everything = (await timeline(runs, run_id, limit=100))["items"]
    started = [item["started_at"] for item in everything]
    assert started == [*sorted(filter(None, started)), *[None] * 7]
    # What hasn't ended gets longer from page to page.
    paged = await pages(runs.api, f"/runs/{run_id}/timeline", limit=4)
    assert [item["node_id"] for item in paged] == [item["node_id"] for item in everything]


async def test_ten_thousand_steps(runs: Runs, parts: Parts) -> None:
    run_id = await runs.submit(fan_out(9_998))
    await parts.orchestrator.start_next_run()
    await parts.complete("start")
    await runs.rows(
        """
        WITH done AS (
            UPDATE steps SET state = 'succeeded', attempt = 1, dispatched_at = ready_at
            WHERE run_id = :id AND state = 'ready' RETURNING node_id, ready_at
        )
        INSERT INTO step_attempts (run_id, node_id, attempt, outcome, started_at, finished_at,
            lease_owner, lease_expires_at)
        SELECT :id, node_id, 1, 'succeeded', ready_at + interval '1 s', ready_at + interval '2 s',
            :owner, now() FROM done
        """,
        id=UUID(run_id),
        owner=uuid4(),
    )
    async with asyncio.timeout(5):
        shown = await timeline(runs, run_id)
    assert shown["attempts"] == 9_999
    assert len(shown["items"]) == 50
    assert len(shown["slowest"]) == 10
    assert shown["work"]["executing"] >= 9_998_000
    await runs.api.post(f"/runs/{run_id}/cancel")


async def test_no_data_is_shown(runs: Runs, parts: Parts) -> None:
    body = workflow(node("a", "constant", value="in-the-settings"), edges=["start a"])
    run_id = await runs.submit(body, {"token": "in-the-input"})
    await play(runs, parts, run_id)
    text = json.dumps(await timeline(runs, run_id))
    assert "in-the-input" not in text
    assert "in-the-settings" not in text


# Why is my run slow? docs/development/slow-runs.md has the same questions.


async def test_slow_because_all_places_are_taken(
    runs: Runs, engine_settings: EngineSettings
) -> None:
    parts = Parts(runs.database, engine_settings.model_copy(update={"engine_max_active_runs": 1}))
    first, second = await runs.submit(chain(1)), await runs.submit(chain(1))
    for _ in range(3):
        await parts.orchestrator.start_next_run()
    await wait(runs, second, 60)
    shown = await timeline(runs, second)
    assert (shown["state"], shown["main_phase"]) == ("pending", "place")
    assert await play(runs, parts, first) == "succeeded"
    assert await play(runs, parts, second) == "succeeded"
    assert (await timeline(runs, second))["main_phase"] == "place"


@pytest.mark.parametrize("was_sent", [True, False], ids=["no worker", "not sent"])
async def test_slow_because_no_worker_takes_the_steps(
    runs: Runs, parts: Parts, *, was_sent: bool
) -> None:
    run_id = await runs.submit(chain(1))
    await parts.orchestrator.start_next_run()
    if was_sent:
        await runs.rows("UPDATE steps SET dispatched_at = now() WHERE state = 'ready'")
    await wait(runs, run_id, 60)
    shown = await timeline(runs, run_id)
    assert shown["main_phase"] == "queue"
    assert (shown["items"][0]["dispatched_at"] is not None) == was_sent
    await runs.rows("UPDATE steps SET dispatched_at = NULL WHERE state = 'ready'")
    await play(runs, parts, run_id)


async def test_slow_because_of_one_step(
    runs: Runs, engine_settings: EngineSettings, outside: Outside
) -> None:
    body = workflow(call("quick"), call("slow", seconds=1), edges=["start quick", "quick slow"])
    run_id = await runs.submit(body)
    async with running(engine_settings, {**BUILTIN_HANDLERS, **outside.handlers()}):
        await runs.finish(run_id)
    shown = await timeline(runs, run_id)
    assert (shown["main_phase"], shown["slowest"][0]["node_id"]) == ("executing", "slow")
    assert shown["slowest"][0]["executing_ms"] >= 1_000 > shown["slowest"][1]["executing_ms"]


async def test_slow_because_somebody_keeps_the_run_locked(
    runs: Runs, engine_settings: EngineSettings
) -> None:
    run_id = await runs.submit(chain(2))
    async with using(runs, run_id), running(engine_settings):
        await asyncio.sleep(2)
    async with running(engine_settings):
        await runs.finish(run_id)
    shown = await timeline(runs, run_id)
    assert shown["main_phase"] in ("place", "queue")
    assert max(shown["phases"]["place"], shown["phases"]["queue"]) >= 1_500


async def test_slow_only_since_a_key_was_repeated(runs: Runs, parts: Parts) -> None:
    """The same request again gives the old run, whose timeline has ended long ago."""
    run_id = await runs.submit(chain(1))
    await play(runs, parts, run_id)
    await wait(runs, run_id, 3_600)
    workflow_id = (await runs.read(run_id))["workflow_id"]
    ((used,),) = await runs.rows("SELECT idempotency_key FROM runs WHERE id = :i", i=UUID(run_id))
    again = await runs.api.post(f"/workflows/{workflow_id}/runs", json={}, headers=key(used))
    assert (again.status_code, again.json()["id"]) == (200, run_id)
    assert (await timeline(runs, run_id))["elapsed_ms"] < 30_000
