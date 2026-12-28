"""What people see of the workers: the registry, and GET /operations. Nothing decides with it."""

import asyncio
from typing import Any
from uuid import UUID, uuid4

import pytest
from engines import Parts, Runs, chain, fan_out, running
from outages import Gate
from processes import Cluster, eventually

from flowforge_engine import registry
from flowforge_engine.config import EngineSettings
from flowforge_engine.handlers import BUILTIN_HANDLERS
from flowforge_engine.registry import Registration

STATE = "SELECT name, state, ended FROM workers ORDER BY started_at"


async def operations(runs: Runs) -> dict[str, Any]:
    response = await runs.api.get("/operations")
    assert response.status_code == 200, response.text
    return dict(response.json())


def registration(parts: Parts, *, ready: bool = True) -> Registration:
    is_ready = asyncio.Event()
    if ready:
        is_ready.set()
    return Registration(parts.storage, uuid4(), BUILTIN_HANDLERS, lambda: 1, is_ready)


async def test_without_anything_the_numbers_are_zero(runs: Runs) -> None:
    assert await operations(runs) == {
        "orchestrator_active": False,
        "runs": {"pending": 0, "running": 0, "parked": 0},
        "steps": {
            "waiting": 0,
            "oldest_waiting_seconds": None,
            "waiting_for_retry": 0,
            "active_leases": 0,
            "expired_leases": 0,
            "recovered_last_day": 0,
        },
        "workers": {
            "starting": 0,
            "healthy": 0,
            "draining": 0,
            "offline": 0,
            "capacity": 0,
            "busy": 0,
        },
        "claims": {"accepted": 0, "refused": 0, "duplicates": 0, "declined": 0},
        "worker_list": [],
    }


async def test_a_worker_from_its_start_to_its_end(cluster: Cluster, runs: Runs) -> None:
    worker = await cluster.worker("w", HANDLER_SECONDS="1", ENGINE_CONCURRENCY="3")
    # It can't receive anything yet, because no orchestrator has created the stream.
    await runs.wait(lambda: _shows(runs, [("w", "starting", None)]))
    await cluster.orchestrator()
    await runs.wait(lambda: _shows(runs, [("w", "healthy", None)]))
    run_id = await runs.submit(fan_out(5))
    await eventually(lambda: cluster.executions.total() == 3)

    async def is_reported() -> bool:
        return bool((await operations(runs))["workers"]["busy"] == 3)

    await runs.wait(is_reported, 2)
    shown = await operations(runs)
    assert shown["orchestrator_active"] is True
    assert shown["runs"] == {"pending": 0, "running": 1, "parked": 0}
    assert shown["steps"]["waiting"] == 2
    assert 0 < shown["steps"]["oldest_waiting_seconds"] < 5
    assert shown["steps"]["active_leases"] == 3
    (entry,) = shown["worker_list"]
    assert entry["node_types"] == [
        "core.condition@1",
        "core.constant@1",
        "core.manual_start@1",
        "core.map_fields@1",
        "core.merge@1",
        "core.pass_through@1",
        "data.combine@1",
        "data.filter@1",
        "data.get@1",
        "data.set_fields@1",
        "http.fetch@1",
        "http.send@1",
    ]
    assert (entry["capacity"], entry["busy"], entry["active_leases"]) == (3, 3, 3)
    assert await runs.finish(run_id) == "succeeded"
    assert await worker.stop() == 0
    shown = await operations(runs)
    assert shown["workers"] == {
        "starting": 0,
        "healthy": 0,
        "draining": 0,
        "offline": 1,
        "capacity": 0,
        "busy": 0,
    }
    assert shown["worker_list"][0]["ended"] == "stopped"
    assert shown["claims"]["accepted"] == 6  # Its last report has the final numbers.


async def _shows(runs: Runs, expected: list[tuple[str, str, str | None]]) -> bool:
    return await runs.rows(STATE) == expected


async def test_a_restarted_worker_is_another_one(cluster: Cluster, runs: Runs) -> None:
    """It has the same name, such as in a container that restarts, but not the same leases."""
    await cluster.orchestrator()
    first = await cluster.worker("w")
    await runs.wait(lambda: _shows(runs, [("w", "healthy", None)]))
    await first.kill()
    await cluster.worker("w")
    expected = [("w", "offline", "silent"), ("w", "healthy", None)]
    await runs.wait(lambda: _shows(runs, expected), 5)
    ids = [worker["id"] for worker in (await operations(runs))["worker_list"]]
    assert len(set(ids)) == 2


async def test_a_killed_worker_is_shown_as_offline_even_without_an_orchestrator(
    runs: Runs, engine_settings: EngineSettings
) -> None:
    parts = Parts(runs.database, engine_settings)
    await registration(parts).report()
    assert (await operations(runs))["workers"]["starting"] == 1
    await asyncio.sleep(0.7)  # Three times the interval between two reports.
    shown = await operations(runs)
    assert (shown["workers"]["offline"], shown["worker_list"][0]["ended"]) == (1, "silent")
    assert await runs.rows("SELECT state FROM workers") == [("starting",)]
    await registry.tidy(parts.storage)
    assert await runs.rows("SELECT state, ended FROM workers") == [("offline", "silent")]
    assert parts.storage.monitor.summary() == {"worker_silent": 1}
    await registry.tidy(parts.storage)
    assert parts.storage.monitor.summary() == {"worker_silent": 1}  # Once for each worker.
    await parts.close()


async def test_a_worker_that_was_only_slow_comes_back(
    runs: Runs, engine_settings: EngineSettings
) -> None:
    parts = Parts(runs.database, engine_settings)
    slow = registration(parts)
    await slow.report()
    await asyncio.sleep(0.7)
    await registry.tidy(parts.storage)
    await slow.report()
    assert await runs.rows("SELECT state, ended FROM workers") == [("starting", None)]
    await parts.close()


async def test_a_late_report_does_not_revive_a_worker_that_said_goodbye(
    runs: Runs, engine_settings: EngineSettings
) -> None:
    parts = Parts(runs.database, engine_settings)
    leaving = registration(parts)
    await leaving.say_goodbye()
    leaving.drain()
    await leaving.report()
    assert await runs.rows("SELECT state, ended FROM workers") == [("offline", "stopped")]
    await parts.close()


async def test_workers_that_are_gone_for_long_are_forgotten(
    runs: Runs, engine_settings: EngineSettings
) -> None:
    parts = Parts(runs.database, engine_settings)
    for _ in range(3):
        await registration(parts).report()
    change = "UPDATE workers SET heartbeat_at = {0}, expires_at = {0} WHERE id = :id"
    ids = [row[0] for row in await runs.rows("SELECT id FROM workers")]
    await runs.rows(change.format("now() - interval '25 h'"), id=ids[0])
    await runs.rows(change.format("now() - interval '23 h'"), id=ids[1])
    await registry.tidy(parts.storage)
    await registry.tidy(parts.storage)
    left = {row[0] for row in await runs.rows("SELECT id FROM workers")}
    assert left == set(ids[1:])
    await parts.close()


async def test_the_work_goes_on_when_nobody_can_report(
    runs: Runs, engine_settings: EngineSettings
) -> None:
    """The registry is only information, so without its table everything else still works."""
    await runs.rows("ALTER TABLE workers RENAME TO workers_away")
    try:
        async with running(engine_settings):
            assert await runs.finish(await runs.submit(chain(3))) == "succeeded"
    finally:
        await runs.rows("ALTER TABLE workers_away RENAME TO workers")


async def test_reports_continue_after_an_outage(
    runs: Runs, gated_settings: EngineSettings, postgres_gate: Gate
) -> None:
    # The registry marks nobody here, so a new report has to be what changes the state.
    async with running(gated_settings):
        await runs.wait(lambda: _is_healthy(runs))
        postgres_gate.close()
        await asyncio.sleep(1)
        assert (await operations(runs))["workers"]["offline"] == 1
        postgres_gate.open()
        await runs.wait(lambda: _is_healthy(runs), 5)


async def _is_healthy(runs: Runs) -> bool:
    return bool((await operations(runs))["workers"]["healthy"] == 1)


async def test_lost_attempts_and_expired_leases_are_counted(
    runs: Runs, engine_settings: EngineSettings
) -> None:
    parts = Parts(runs.database, engine_settings)
    run_id = await runs.submit(chain(1))
    await parts.orchestrator.start_next_run()
    await parts.claim()
    await runs.rows("UPDATE step_attempts SET lease_expires_at = now() - interval '1 s'")
    steps = (await operations(runs))["steps"]
    assert (steps["active_leases"], steps["expired_leases"]) == (0, 1)
    assert await parts.orchestrator.end_next_lost_attempt()
    steps = (await operations(runs))["steps"]
    assert (steps["expired_leases"], steps["recovered_last_day"], steps["waiting"]) == (0, 1, 1)
    await runs.rows("UPDATE step_attempts SET finished_at = now() - interval '25 h'")
    assert (await operations(runs))["steps"]["recovered_last_day"] == 0
    await runs.rows("DELETE FROM runs WHERE id = :id", id=UUID(run_id))
    await parts.close()


async def test_the_numbers_contain_nothing_of_a_workflow(cluster: Cluster, runs: Runs) -> None:
    await cluster.orchestrator()
    await cluster.worker("w")
    run_id = await runs.submit(chain(2), {"secret": "do-not-show-this"})
    assert await runs.finish(run_id) == "succeeded"
    answer = (await runs.api.get("/operations")).text
    assert "do-not-show-this" not in answer
    assert run_id not in answer
    assert "s00000" not in answer


@pytest.mark.parametrize("number", [1, 150])
async def test_the_list_of_workers_is_limited(
    runs: Runs, engine_settings: EngineSettings, number: int
) -> None:
    parts = Parts(runs.database, engine_settings)
    for _ in range(number):
        await registration(parts).report()
    await runs.rows("UPDATE workers SET expires_at = now() + interval '1 h'")
    shown = await operations(runs)
    assert shown["workers"]["starting"] == number
    assert shown["workers"]["capacity"] == 4 * number
    assert len(shown["worker_list"]) == min(100, number)
    await parts.close()
