"""Schedules: their API and the scheduler, with a real PostgreSQL.

Nothing waits for a time to come: the tests move next_at into the past instead.
"""

import asyncio
import json
import logging
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from conftest import Stack
from engines import Runs, node, running, workflow
from helpers import content, create, match, pages, publish, published
from outages import Gate, OwnRedis
from processes import STARTED, eventually
from sqlalchemy import text

from flowforge_engine.config import EngineSettings
from flowforge_scheduler import occurrences
from flowforge_scheduler.config import SchedulerSettings
from flowforge_scheduler.main import run_scheduler
from flowforge_scheduler.occurrences import UnhandledScheduleError, handle_next
from flowforge_shared import runs as saved_runs

# In this order: the switch is opened before the API of `runs` starts, and nothing_remains
# ends after its pool is closed.
pytestmark = pytest.mark.usefixtures("nothing_remains", "retries_enabled", "no_schedules")

HOURLY = 3600
FIVE_AND_A_HALF_HOURS = timedelta(hours=5, minutes=30)


@pytest.fixture
async def no_schedules(runs: Runs) -> None:
    await runs.rows("TRUNCATE schedules CASCADE")


@pytest.fixture
def scheduler_settings(runs: Runs, engine_database: str) -> SchedulerSettings:
    return SchedulerSettings(postgres_db=engine_database, scheduler_poll_seconds=0.05)


@pytest.fixture
async def processes(stack: Stack, log: Path) -> AsyncIterator["Schedulers"]:
    started = Schedulers(stack, log)
    yield started
    for process in started.processes:
        if process.returncode is None:
            process.kill()
            await process.wait()


class Schedulers:
    def __init__(self, stack: Stack, log: Path) -> None:
        self.environment = {
            **stack.environment,
            "POSTGRES_DB": "engine_test",
            "SCHEDULER_POLL_SECONDS": "0.05",
        }
        self.folder = log.parent
        self.processes: list[asyncio.subprocess.Process] = []
        self.outputs: list[Path] = []

    async def start(self) -> asyncio.subprocess.Process:
        output = self.folder / f"scheduler-{len(self.processes)}.jsonl"
        with output.open("w") as file:
            process = await asyncio.create_subprocess_exec(
                sys.executable, "-m", "flowforge_scheduler", env=self.environment, stdout=file
            )
        self.processes.append(process)
        self.outputs.append(output)
        STARTED.append(process)
        await eventually(lambda: "Scheduler started" in output.read_text())
        return process

    def logged(self) -> list[dict[str, Any]]:
        lines = [line for output in self.outputs for line in output.read_text().splitlines()]
        return [json.loads(line) for line in lines]


async def schedule(runs: Runs, workflow_id: str | None = None, **body: Any) -> dict[str, Any]:
    workflow_id = workflow_id or await published(runs.api)
    if "cron" not in body:
        body.setdefault("interval_seconds", HOURLY)
    response = await runs.api.post(f"/workflows/{workflow_id}/schedules", json=body)
    assert response.status_code == 201, response.text
    assert response.headers["etag"] == '"1"'
    return dict(response.json())


async def read(runs: Runs, schedule_id: str) -> dict[str, Any]:
    response = await runs.api.get(f"/schedules/{schedule_id}")
    assert response.status_code == 200, response.text
    return dict(response.json())


async def history(runs: Runs, schedule_id: str) -> list[dict[str, Any]]:
    return await pages(runs.api, f"/schedules/{schedule_id}/occurrences", limit=2)


async def make_due(runs: Runs, ago: timedelta = timedelta(0)) -> None:
    """As if nobody had looked since then. An interval keeps its grid."""
    await runs.rows(
        "UPDATE schedules SET next_at = now() - CAST(:ago AS interval),"
        " anchor_at = now() - CAST(:ago AS interval)"
        " - make_interval(secs => coalesce(interval_seconds, 0))"
        " WHERE enabled",
        ago=ago,
    )


async def work(runs: Runs, settings: SchedulerSettings) -> int:
    """Handle everything that is due, and say how much that was."""
    handled = 0
    while await handle_next(runs.database, settings):
        handled += 1
        assert handled < 1000
    return handled


async def count(runs: Runs, table: str = "runs") -> int:
    ((number,),) = await runs.rows(f"SELECT count(*) FROM {table}")  # noqa: S608
    return int(number)


def when(value: str) -> datetime:
    return datetime.fromisoformat(value)


async def test_a_schedule_is_created_listed_changed_paused_and_deleted(runs: Runs) -> None:
    workflow_id = await published(runs.api)
    created = await schedule(runs, workflow_id, cron="30 2 * * *", time_zone="Europe/Berlin")
    path = f"/schedules/{created['id']}"
    assert created["workflow_version"] == created["latest_version"] == 1
    assert (created["enabled"], created["paused_reason"], created["overdue"]) == (True, None, False)
    assert (created["missed"], created["overlap"], created["input"]) == ("skip", "allow", {})
    assert len(created["next_occurrences"]) == 5
    assert created["next_occurrences"][0] == created["next_at"]
    assert await read(runs, created["id"]) == created

    other = await schedule(runs, input={"n": 1})
    listed = await pages(runs.api, "/schedules", limit=1)
    assert [item["id"] for item in listed] == [other["id"], created["id"]]
    assert "input" not in listed[0]
    only = await pages(runs.api, "/schedules", workflow_id=workflow_id)
    assert [item["id"] for item in only] == [created["id"]]

    assert (await runs.api.patch(path, json={"overlap": "skip"})).status_code == 428
    refused = await runs.api.patch(path, json={"overlap": "skip"}, headers=match(9))
    assert refused.status_code == 412
    changed = await runs.api.patch(
        path, json={"interval_seconds": 60, "input": {"n": 2}}, headers=match(1)
    )
    assert changed.status_code == 200, changed.text
    assert (changed.json()["cron"], changed.json()["interval_seconds"]) == (None, 60)
    assert changed.headers["etag"] == '"2"'
    assert when(changed.json()["next_at"]) - datetime.now(UTC) < timedelta(seconds=61)
    same = await runs.api.patch(path, json={"input": {"n": 2}}, headers=match(2))
    assert same.headers["etag"] == '"2"'

    paused = (await runs.api.post(f"{path}/pause")).json()
    assert (paused["enabled"], paused["paused_reason"]) == (False, "by_person")
    assert (paused["next_at"], paused["next_occurrences"]) == (None, [])
    assert [i["id"] for i in await pages(runs.api, "/schedules", enabled=False)] == [created["id"]]
    resumed = (await runs.api.post(f"{path}/resume")).json()
    assert (resumed["enabled"], resumed["paused_reason"], resumed["revision"]) == (True, None, 4)

    # A newer version: the schedule stays on its own, and can be moved to it.
    draft = (await runs.api.get(f"/workflows/{workflow_id}")).json()
    await publish(runs.api, draft)
    assert (await read(runs, created["id"]))["latest_version"] == 2
    moved = await runs.api.patch(path, json={"version": None}, headers=match(4))
    assert moved.json()["workflow_version"] == 2

    assert (await runs.api.delete(path)).status_code == 204
    for response in (
        await runs.api.get(path),
        await runs.api.get(f"{path}/occurrences"),
        await runs.api.post(f"{path}/resume"),
    ):
        assert response.status_code == 404
    assert [item["id"] for item in await pages(runs.api, "/schedules")] == [other["id"]]
    assert await count(runs, "schedules") == 2


async def test_overdue_says_that_no_scheduler_works(runs: Runs) -> None:
    created = await schedule(runs)
    await make_due(runs, timedelta(seconds=30))
    assert not (await read(runs, created["id"]))["overdue"]
    await make_due(runs, timedelta(seconds=90))
    assert (await read(runs, created["id"]))["overdue"]


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({}, "body.cron"),
        ({"cron": "* * * * *", "interval_seconds": 60}, "body.cron"),
        ({"cron": "0 0 30 2 *"}, "body.cron"),
        ({"cron": "secret-text"}, "body.cron"),
        ({"interval_seconds": 59}, "body.interval_seconds"),
        ({"interval_seconds": 60, "time_zone": "Mars/Base"}, "body.time_zone"),
        ({"interval_seconds": 60, "time_zone": "../etc/passwd"}, "body.time_zone"),
    ],
)
async def test_wrong_cadences_are_field_errors(
    runs: Runs, body: dict[str, Any], field: str
) -> None:
    workflow_id = await published(runs.api)
    for path in (f"/workflows/{workflow_id}/schedules", "/schedules/preview"):
        response = await runs.api.post(path, json=body)
        assert response.status_code == 422, response.text
        assert response.json()["error"]["fields"][0].startswith(f"{field}: ")
        assert "secret-text" not in response.text
    assert await count(runs, "schedules") == 0


async def test_preview_shows_the_next_five_and_saves_nothing(runs: Runs) -> None:
    body = {"cron": "0 12 * * *", "time_zone": "Europe/Berlin"}
    response = await runs.api.post("/schedules/preview", json=body)
    assert response.status_code == 200, response.text
    found = [when(at) for at in response.json()["occurrences"]]
    assert len(found) == 5
    assert all(at.hour in (10, 11) for at in found)
    assert await count(runs, "schedules") == 0


async def test_what_can_not_be_run_is_not_scheduled(runs: Runs) -> None:
    draft = await create(runs.api)
    path = f"/workflows/{draft['id']}/schedules"
    body: dict[str, Any] = {"interval_seconds": 60}
    unpublished = await runs.api.post(path, json=body)
    assert unpublished.json()["error"]["code"] == "workflow_not_published"
    await publish(runs.api, draft)
    missing = await runs.api.post(path, json=body | {"version": 7})
    assert missing.json()["error"]["code"] == "version_not_found"
    large = await runs.api.post(path, json=body | {"input": {"text": "x" * 1024 * 1024}})
    assert large.status_code == 413

    created = await schedule(runs, draft["id"])
    await runs.api.post(f"/schedules/{created['id']}/pause")
    archived = await runs.api.post(f"/workflows/{draft['id']}/archive", headers=match(2))
    assert archived.status_code == 200
    for response in (
        await runs.api.post(path, json=body),
        await runs.api.post(f"/schedules/{created['id']}/resume"),
        await runs.api.patch(
            f"/schedules/{created['id']}", json={"overlap": "skip"}, headers=match(2)
        ),
    ):
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "workflow_archived"


async def test_a_due_schedule_gets_one_run_and_a_next_time(
    runs: Runs, scheduler_settings: SchedulerSettings, caplog: pytest.LogCaptureFixture
) -> None:
    created = await schedule(runs, input={"secret": "do-not-log"})
    assert await work(runs, scheduler_settings) == 0
    await make_due(runs)
    with caplog.at_level(logging.INFO):
        assert await work(runs, scheduler_settings) == 1
    (occurrence,) = await history(runs, created["id"])
    assert (occurrence["outcome"], occurrence["missed"]) == ("run_created", 0)
    run = await runs.read(occurrence["run_id"])
    assert (run["state"], run["input"]) == ("pending", {"secret": "do-not-log"})
    assert run["trigger"] == "schedule"
    ((key,),) = await runs.rows("SELECT idempotency_key FROM runs")
    due_at = when(occurrence["due_at"]).isoformat()
    assert key == f"schedule:{created['id']}:{due_at}"
    taken = await runs.api.post(
        f"/workflows/{run['workflow_id']}/runs", json={}, headers={"Idempotency-Key": key}
    )
    assert taken.json()["error"]["code"] == "reserved_idempotency_key"
    after = await read(runs, created["id"])
    assert when(after["next_at"]) == when(occurrence["due_at"]) + timedelta(hours=1)
    assert after["revision"] == 1, "an ETag has to stay valid while the schedule works"
    (record,) = (r for r in caplog.records if getattr(r, "event", "") == "schedule.run_created")
    assert "do-not-log" not in str(vars(record))

    # The clock went back: the same occurrence is never handled twice.
    await runs.rows("UPDATE schedules SET next_at = :at", at=when(occurrence["due_at"]))
    anchor = when(due_at) - timedelta(hours=1)
    await runs.rows("UPDATE schedules SET anchor_at = :at", at=anchor)
    assert await work(runs, scheduler_settings) >= 1
    assert (await count(runs), await count(runs, "schedule_occurrences")) == (1, 1)


async def test_four_schedulers_create_one_run_for_each_occurrence(
    runs: Runs, processes: Schedulers
) -> None:
    workflow_id = await published(runs.api)
    for _ in range(100):
        await schedule(runs, workflow_id)
    for _ in range(4):
        await processes.start()
    await make_due(runs)

    async def all_done() -> bool:
        return await count(runs, "schedule_occurrences") >= 100

    await runs.wait(all_done)
    await asyncio.sleep(0.3)  # A second run would appear now.
    assert await count(runs) == 100
    assert await runs.rows("SELECT count(DISTINCT schedule_id) FROM schedule_occurrences") == [
        (100,)
    ]
    entries = processes.logged()
    assert [e for e in entries if e["level"] == "ERROR"] == []
    created = [e for e in entries if e.get("event") == "schedule.run_created"]
    assert len({e["run_id"] for e in created}) == len(created) == 100
    for process in processes.processes:
        process.terminate()
        assert await asyncio.wait_for(process.wait(), 15) == 0


WAITING = (
    "SELECT count(*) FROM pg_stat_activity"
    " WHERE application_name = 'flowforge-scheduler' AND wait_event_type = 'Lock'"
)


async def test_a_killed_scheduler_leaves_nothing_and_the_next_one_no_second_run(
    runs: Runs, processes: Schedulers
) -> None:
    created = await schedule(runs)
    await make_due(runs)
    # The run is inserted, but the occurrence can't be, so the transaction is still open.
    async with runs.database.begin() as blocking:
        await blocking.execute(text("LOCK TABLE schedule_occurrences IN SHARE MODE"))
        process = await processes.start()

        async def is_waiting() -> bool:
            return await runs.rows(WAITING) == [(1,)]

        await runs.wait(is_waiting)
        process.kill()
        await process.wait()
    assert await count(runs) == 0

    second = await processes.start()

    async def ran() -> bool:
        return await count(runs) == 1

    await runs.wait(ran)
    second.kill()  # After the commit this time.
    await second.wait()
    await processes.start()
    await asyncio.sleep(0.5)
    assert await count(runs) == 1
    assert [o["outcome"] for o in await history(runs, created["id"])] == ["run_created"]


async def test_a_rolled_back_occurrence_is_handled_again(
    runs: Runs, scheduler_settings: SchedulerSettings, monkeypatch: pytest.MonkeyPatch
) -> None:
    await schedule(runs)
    await make_due(runs)
    due = await runs.rows("SELECT next_at FROM schedules")

    async def create_and_fail(*args: Any, **kwargs: Any) -> None:
        await saved_runs.create_run(*args, **kwargs)
        raise RuntimeError("cut off before the commit")

    monkeypatch.setattr(occurrences, "create_run", create_and_fail)
    with pytest.raises(UnhandledScheduleError):
        await handle_next(runs.database, scheduler_settings)
    assert (await count(runs), await count(runs, "schedule_occurrences")) == (0, 0)
    assert await runs.rows("SELECT next_at FROM schedules") == due
    monkeypatch.undo()
    assert await work(runs, scheduler_settings) == 1
    assert await count(runs) == 1


async def test_one_broken_schedule_does_not_stop_the_others(
    runs: Runs, scheduler_settings: SchedulerSettings
) -> None:
    broken = await schedule(runs)
    await schedule(runs)
    await make_due(runs)
    # Due longest, with a time zone that this machine doesn't know.
    await runs.rows(
        "UPDATE schedules SET time_zone = 'Gone/Zone', next_at = next_at - interval '1 s'"
        " WHERE id = :id",
        id=UUID(broken["id"]),
    )
    async with scheduling(scheduler_settings):

        async def ran() -> bool:
            return await count(runs) == 1

        await runs.wait(ran)


@asynccontextmanager
async def scheduling(settings: SchedulerSettings) -> AsyncIterator[None]:
    stopping = asyncio.Event()
    task = asyncio.create_task(run_scheduler(settings, stopping))
    try:
        yield
    finally:
        stopping.set()
        await task


@pytest.mark.parametrize(
    ("missed", "expected"),
    [("skip", ("skipped_missed", 6, 0)), ("latest", ("run_created", 5, 1))],
)
async def test_after_a_downtime(
    runs: Runs,
    scheduler_settings: SchedulerSettings,
    missed: str,
    expected: tuple[str, int, int],
) -> None:
    created = await schedule(runs, missed=missed)
    await make_due(runs, FIVE_AND_A_HALF_HOURS)
    assert await work(runs, scheduler_settings) == 1
    (occurrence,) = await history(runs, created["id"])
    assert (occurrence["outcome"], occurrence["missed"], await count(runs)) == expected
    assert occurrence["missed_at_least"] is False
    next_at = when((await read(runs, created["id"]))["next_at"])
    assert timedelta(0) < next_at - datetime.now(UTC) <= timedelta(minutes=31)


async def test_overlap_skip_waits_for_the_end_of_the_run(
    runs: Runs, scheduler_settings: SchedulerSettings
) -> None:
    created = await schedule(runs, overlap="skip")
    for _ in range(2):
        await make_due(runs)
        await work(runs, scheduler_settings)
    newest, first = await history(runs, created["id"])
    assert (first["outcome"], newest["outcome"]) == ("run_created", "skipped_overlap")
    assert (await runs.api.post(f"/runs/{first['run_id']}/cancel")).status_code == 200
    await make_due(runs)
    await work(runs, scheduler_settings)
    assert (await history(runs, created["id"]))[0]["outcome"] == "run_created"
    assert await count(runs) == 2
    # With allow, a run that hasn't ended is no reason.
    response = await runs.api.patch(
        f"/schedules/{created['id']}", json={"overlap": "allow"}, headers=match(1)
    )
    assert response.status_code == 200, response.text
    await make_due(runs)
    await work(runs, scheduler_settings)
    assert await count(runs) == 3


async def test_resume_goes_on_from_now(runs: Runs, scheduler_settings: SchedulerSettings) -> None:
    created = await schedule(runs, missed="latest")
    path = f"/schedules/{created['id']}"
    await runs.api.post(f"{path}/pause")
    await runs.rows("UPDATE schedules SET anchor_at = anchor_at - interval '10 h'")
    assert await work(runs, scheduler_settings) == 0
    resumed = (await runs.api.post(f"{path}/resume")).json()
    assert timedelta(0) < when(resumed["next_at"]) - datetime.now(UTC) <= timedelta(hours=1)
    assert await work(runs, scheduler_settings) == 0
    assert await history(runs, created["id"]) == []


async def test_an_archived_workflow_pauses_its_schedule(
    runs: Runs, scheduler_settings: SchedulerSettings
) -> None:
    workflow_id = await published(runs.api, content())
    created = await schedule(runs, workflow_id)
    await runs.api.post(f"/workflows/{workflow_id}/archive", headers=match(2))
    await make_due(runs)
    assert await work(runs, scheduler_settings) == 1
    after = await read(runs, created["id"])
    assert (after["enabled"], after["paused_reason"]) == (False, "workflow_archived")
    assert after["revision"] == 2
    assert [o["outcome"] for o in await history(runs, created["id"])] == ["workflow_archived"]
    assert await count(runs) == 0


async def test_format_2_is_refused_while_the_switch_is_off(
    runs: Runs, scheduler_settings: SchedulerSettings
) -> None:
    body = workflow(node("a") | {"retry": {"max_retries": 1}}, edges=["start a"])
    created = await schedule(runs, await published(runs.api, body))
    await make_due(runs)
    off = scheduler_settings.model_copy(update={"api_retries_enabled": False})
    assert await work(runs, off) == 1
    (occurrence,) = await history(runs, created["id"])
    assert (occurrence["outcome"], occurrence["reason"]) == ("refused", "retries_not_enabled")
    assert (await read(runs, created["id"]))["paused_reason"] == "invalid_version"
    assert await count(runs) == 0

    assert (await runs.api.post(f"/schedules/{created['id']}/resume")).status_code == 200
    # An old worker only for the moment: the occurrence is refused, and the schedule goes on.
    await runs.rows(
        "INSERT INTO workers (id, name, version, node_types, capacity, busy, state, counts,"
        " started_at, heartbeat_at, expires_at) VALUES (:id, 'old', '0', '{}', 1, 0, 'healthy',"
        " '{}', now(), now(), now() + interval '1 h')",
        id=uuid4(),
    )
    await make_due(runs)
    on = scheduler_settings.model_copy(update={"api_retries_enabled": True})
    assert await work(runs, on) == 1
    assert (await history(runs, created["id"]))[0]["reason"] == "workers_outdated"
    assert (await read(runs, created["id"]))["enabled"]
    assert await count(runs) == 0


async def finished(runs: Runs, schedule_id: str) -> str:
    (occurrence,) = await history(runs, schedule_id)
    return await runs.finish(occurrence["run_id"])


async def test_a_scheduled_run_is_executed_end_to_end(
    runs: Runs, engine_settings: EngineSettings, processes: Schedulers
) -> None:
    created = await schedule(runs, cron="* * * * *", input={"n": 1})
    async with running(engine_settings):
        await processes.start()
        await runs.rows("UPDATE schedules SET next_at = now()")

        async def ran() -> bool:
            return bool(await history(runs, created["id"]))

        await runs.wait(ran)
        occurrence = (await history(runs, created["id"]))[-1]
        assert await runs.finish(occurrence["run_id"]) == "succeeded"


async def test_redis_is_not_needed_to_create_a_run(
    runs: Runs,
    scheduler_settings: SchedulerSettings,
    engine_settings: EngineSettings,
    own_redis: OwnRedis,
) -> None:
    created = await schedule(runs)
    await make_due(runs)
    own_redis.stop()
    async with scheduling(scheduler_settings):

        async def ran() -> bool:
            return await count(runs) == 1

        await runs.wait(ran)
    own_redis.start()
    async with running(engine_settings.model_copy(update={"redis_port": own_redis.port})):
        assert await finished(runs, created["id"]) == "succeeded"


async def test_the_scheduler_survives_an_outage_of_postgres(
    runs: Runs, scheduler_settings: SchedulerSettings, postgres_gate: Gate
) -> None:
    await schedule(runs)
    gated = scheduler_settings.model_copy(
        update={
            "postgres_port": postgres_gate.port,
            "dependency_timeout_seconds": 0.5,
            "database_timeout_seconds": 1.0,
        }
    )
    postgres_gate.close()
    async with scheduling(gated):
        await make_due(runs)
        await eventually(lambda: postgres_gate.connections >= 2)
        assert await count(runs) == 0
        postgres_gate.open()

        async def ran() -> bool:
            return await count(runs) == 1

        await runs.wait(ran)
