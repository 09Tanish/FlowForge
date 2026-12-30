"""What is deleted, what never is, and removing the data of a run, with a real PostgreSQL.

Nothing waits for 90 days: the tests move the times into the past instead.
"""

import asyncio
import json
import logging
from time import monotonic
from typing import Any
from uuid import UUID, uuid4

import pytest
from engines import Parts, Runs, chain, fan_out, node, play, queued, using, workflow
from helpers import create, key, publish
from nodes import Outside, call
from sqlalchemy import text

from flowforge_engine.config import EngineSettings
from flowforge_engine.handlers import BUILTIN_HANDLERS
from flowforge_scheduler import retention
from flowforge_scheduler.config import SchedulerSettings
from flowforge_scheduler.main import run_scheduler
from flowforge_scheduler.retention import KEEP_RUNS, Retention
from flowforge_shared.database import transaction
from flowforge_shared.retention import delete_chain

pytestmark = pytest.mark.usefixtures("nothing_remains", "retries_enabled", "no_schedules")

BAD = "authentication_failed"
TABLES = {
    "runs": "id",
    "steps": "run_id",
    "step_attempts": "run_id",
    "step_outputs": "run_id",
    "run_events": "run_id",
    "run_reviews": "run_id",
    "schedule_occurrences": "run_id",
}


@pytest.fixture
async def no_schedules(runs: Runs) -> None:
    await runs.rows("TRUNCATE schedules CASCADE")


@pytest.fixture
def parts(runs: Runs, engine_settings: EngineSettings, outside: Outside) -> Parts:
    return Parts(runs.database, engine_settings, {**BUILTIN_HANDLERS, **outside.handlers()})


@pytest.fixture
def cleaning(runs: Runs, engine_database: str) -> SchedulerSettings:
    return SchedulerSettings(
        postgres_db=engine_database, scheduler_poll_seconds=0.05, retention_enabled=True
    )


async def clean(runs: Runs, settings: SchedulerSettings) -> None:
    """One complete pass."""
    job = Retention()
    while await job.delete_some(runs.database, settings):
        pass


async def age(runs: Runs, days: float, *run_ids: str) -> None:
    await runs.rows(
        "UPDATE runs SET finished_at = now() - :days * interval '1 day' WHERE id = ANY(:ids)",
        days=days,
        ids=[UUID(one) for one in run_ids],
    )


async def review(runs: Runs, run_id: str, status: str = "resolved", days: float = 91) -> None:
    answer = await runs.api.put(f"/failures/{run_id}/review", json={"status": status})
    assert answer.status_code == 200, answer.text
    await runs.rows(
        "UPDATE run_reviews SET updated_at = now() - :days * interval '1 day' WHERE run_id = :id",
        days=days,
        id=UUID(run_id),
    )


async def rows_of(runs: Runs, run_id: str) -> int:
    counts = [
        (
            await runs.rows(
                f"SELECT count(*) FROM {table} WHERE {name} = :id",  # noqa: S608
                id=UUID(run_id),
            )
        )[0][0]
        for table, name in TABLES.items()
    ]
    return sum(counts)


async def left(runs: Runs, *run_ids: str) -> list[bool]:
    return [bool(await rows_of(runs, one)) for one in run_ids]


async def succeeded(runs: Runs, parts: Parts) -> str:
    run_id = await runs.submit(chain(2), {"secret": "sk-synthetic"})
    assert await play(runs, parts, run_id) == "succeeded"
    return run_id


async def recovered(runs: Runs, parts: Parts, *, twice: bool = False) -> Any:
    """Runs that continue each other. The last one succeeds with a result of the first one."""
    send = call("send", BAD, *([BAD] if twice else []))
    body = workflow(node("load"), send, edges=["start load", "load send"])
    run_ids = [await runs.submit(body, {"secret": "sk-synthetic"})]
    assert await play(runs, parts, run_ids[0]) == "failed"
    for state in ["failed", "succeeded"] if twice else ["succeeded"]:
        answer = await runs.api.post(f"/runs/{run_ids[-1]}/recovery", json={})
        assert answer.status_code == 201, answer.text
        run_ids.append(answer.json()["id"])
        assert await play(runs, parts, run_ids[-1]) == state
    return run_ids


async def test_only_old_runs_that_have_ended_are_deleted(
    runs: Runs, parts: Parts, cleaning: SchedulerSettings
) -> None:
    old, recent = await succeeded(runs, parts), await succeeded(runs, parts)
    pending, running = await runs.submit(chain(1)), await runs.submit(chain(1))
    while (await runs.read(running))["state"] == "pending":
        await parts.orchestrator.start_next_run()
    await age(runs, 91, old)
    await age(runs, 89, recent)
    await runs.rows(
        "UPDATE runs SET created_at = now() - interval '1 year', started_at = CASE WHEN "
        "started_at IS NOT NULL THEN now() - interval '1 year' END WHERE id = ANY(:ids)",
        ids=[UUID(pending), UUID(running)],
    )
    await clean(runs, cleaning)
    assert await left(runs, old, recent, pending, running) == [False, True, True, True]
    assert (await runs.api.get(f"/runs/{old}")).status_code == 404
    for one in (pending, running):
        assert (await runs.api.post(f"/runs/{one}/cancel")).status_code == 200


async def test_a_failure_stays_until_somebody_has_reviewed_it(
    runs: Runs, parts: Parts, cleaning: SchedulerSettings
) -> None:
    run_ids = []
    for _ in range(5):
        run_ids.append(await runs.submit(workflow(call("send", BAD), edges=["start send"])))
        assert await play(runs, parts, run_ids[-1]) == "failed"
    _unseen, investigated, just_now, resolved, ignored = run_ids
    await age(runs, 400, *run_ids)
    await review(runs, investigated, "investigating")
    await review(runs, just_now, "resolved", days=89)
    await review(runs, resolved, "resolved")
    await review(runs, ignored, "ignored")
    await clean(runs, cleaning)
    assert await left(runs, *run_ids) == [True, True, True, False, False]


async def test_a_chain_is_deleted_as_a_whole_or_not_at_all(
    runs: Runs, parts: Parts, cleaning: SchedulerSettings
) -> None:
    run_ids = await recovered(runs, parts, twice=True)
    first, second, last = run_ids
    await age(runs, 400, first, second)
    await review(runs, first)
    await review(runs, second)
    await clean(runs, cleaning)
    assert await left(runs, *run_ids) == [True] * 3, "the last one ended just now"
    await age(runs, 91, last)
    await review(runs, first, "investigating")
    await clean(runs, cleaning)
    assert await left(runs, *run_ids) == [True] * 3, "one of them isn't reviewed"
    await review(runs, first)
    await clean(runs, cleaning)
    assert await left(runs, *run_ids) == [False] * 3


async def test_a_chain_that_goes_on_is_kept(
    runs: Runs, parts: Parts, cleaning: SchedulerSettings
) -> None:
    first = await runs.submit(workflow(call("send", BAD), edges=["start send"]))
    assert await play(runs, parts, first) == "failed"
    await age(runs, 400, first)
    await review(runs, first)
    following = (await runs.api.post(f"/runs/{first}/recovery", json={})).json()["id"]
    await clean(runs, cleaning)
    async with transaction(runs.database, 5) as session:
        assert await delete_chain(session, UUID(first), KEEP_RUNS) == 0
    assert await left(runs, first, following) == [True, True]
    assert await play(runs, parts, following) == "succeeded"


async def test_a_run_in_use_is_left_for_the_next_time(
    runs: Runs, parts: Parts, cleaning: SchedulerSettings
) -> None:
    run_ids = await recovered(runs, parts)
    await age(runs, 91, *run_ids)
    await review(runs, run_ids[0])
    for held in run_ids:
        async with using(runs, held):
            await asyncio.wait_for(clean(runs, cleaning), 10)
            answer = await runs.api.post(f"/runs/{run_ids[0]}/empty")
            assert (answer.status_code, answer.json()["error"]["code"]) == (409, "run_in_use")
        assert await left(runs, *run_ids) == [True, True]
    await clean(runs, cleaning)
    assert await left(runs, *run_ids) == [False, False]


@pytest.mark.parametrize("what", ["recovery", "review"])
async def test_whoever_comes_during_the_deletion_finds_nothing(
    runs: Runs, parts: Parts, what: str
) -> None:
    run_id = await runs.submit(workflow(call("send", BAD), edges=["start send"]))
    assert await play(runs, parts, run_id) == "failed"
    await age(runs, 91, run_id)
    await review(runs, run_id)
    async with transaction(runs.database, 10) as session:
        assert await delete_chain(session, UUID(run_id), KEEP_RUNS) == 1
        if what == "recovery":
            request = runs.api.post(f"/runs/{run_id}/recovery", json={})
        else:
            request = runs.api.put(f"/failures/{run_id}/review", json={"status": "investigating"})
        waiting = await queued(runs, request)
    assert (await waiting).status_code == 404
    assert await left(runs, run_id) == [False]


async def test_two_at_once_delete_everything_once(
    runs: Runs, parts: Parts, cleaning: SchedulerSettings
) -> None:
    run_ids = [await succeeded(runs, parts) for _ in range(6)]
    await age(runs, 91, *run_ids)
    await asyncio.gather(clean(runs, cleaning), clean(runs, cleaning))
    await clean(runs, cleaning)
    assert not any(await left(runs, *run_ids))


async def test_the_largest_run_fits_into_one_transaction(
    runs: Runs, cleaning: SchedulerSettings
) -> None:
    run_id = await runs.submit(fan_out(9_999))
    assert (await runs.api.post(f"/runs/{run_id}/cancel")).status_code == 200
    # As if each step had been executed.
    for statement in (
        "INSERT INTO step_attempts (run_id, node_id, attempt, outcome, started_at, finished_at, "
        "lease_owner, lease_expires_at) SELECT run_id, node_id, 1, 'succeeded', now(), now(), "
        "run_id, now() FROM steps WHERE run_id = :id",
        "INSERT INTO step_outputs (run_id, node_id, port, data) "
        "SELECT run_id, node_id, 'main', '{}' FROM steps WHERE run_id = :id",
        "INSERT INTO run_events (run_id, sequence, type, node_id, attempt, occurred_at) "
        "SELECT run_id, 2 + row_number() OVER (), type, node_id, 1, now() FROM steps, "
        "unnest(ARRAY['step_started', 'step_succeeded']) AS type WHERE run_id = :id",
    ):
        await runs.rows(statement, id=UUID(run_id))
    assert await rows_of(runs, run_id) > 50_000
    await age(runs, 91, run_id)
    started = monotonic()
    # Shorter than what it takes, so that only the time for a chain can be enough.
    await clean(runs, cleaning.model_copy(update={"database_timeout_seconds": 1}))
    assert monotonic() - started < retention.CHAIN_SECONDS / 2
    assert await left(runs, run_id) == [False]


async def test_occurrences_sessions_and_the_log(runs: Runs, cleaning: SchedulerSettings) -> None:
    created = await create(runs.api, chain(1))
    await publish(runs.api, created)
    body = {"cron": "0 5 * * *", "time_zone": "UTC"}
    made = await runs.api.post(f"/workflows/{created['id']}/schedules", json=body)
    assert made.status_code == 201, made.text
    user = uuid4()
    async with runs.database.begin() as connection:
        await connection.execute(
            text("""
                INSERT INTO schedule_occurrences (schedule_id, due_at, outcome, created_at)
                SELECT :schedule, now() - days * interval '1 day', 'skipped_missed',
                    now() - days * interval '1 day' FROM unnest(ARRAY[89, 91]) AS days
            """),
            {"schedule": UUID(made.json()["id"])},
        )
        await connection.execute(
            text("""
                INSERT INTO users (id, name, password_hash, must_change_password, role)
                VALUES (:user, :name, 'x', false, 'viewer')
            """),
            {"user": user, "name": f"kept-{user.hex[:8]}"},
        )
        # Expired long ago, signed out long ago, expired lately, and still in use.
        await connection.execute(
            text("""
                INSERT INTO user_sessions (id, user_id, token_hash, expires_at, ended_at)
                SELECT gen_random_uuid(), :user, name, now() + expires * interval '1 day',
                    now() + ended * interval '1 day'
                FROM (VALUES ('a', -31, NULL), ('b', 5, -31), ('c', -29, NULL), ('d', 5, NULL))
                    AS given (name, expires, ended)
            """),
            {"user": user},
        )
        # More than two portions.
        await connection.execute(
            text("""
                INSERT INTO audit_log (at, user_id, action)
                SELECT now() - days * interval '1 day', :user, 'sign_in'
                FROM unnest(array_fill(366, ARRAY[2500]) || ARRAY[364, 0]) AS days
            """),
            {"user": user},
        )
    await clean(runs, cleaning)
    kept = "SELECT (now() - created_at) < interval '90 days' FROM schedule_occurrences"
    assert await runs.rows(kept) == [(True,)]
    kept = "SELECT token_hash FROM user_sessions WHERE user_id = :user ORDER BY 1"
    assert await runs.rows(kept, user=user) == [("c",), ("d",)]
    kept = "SELECT count(*) FROM audit_log WHERE user_id = :user"
    assert await runs.rows(kept, user=user) == [(2,)]
    assert await runs.rows("SELECT count(*) FROM users WHERE id = :user", user=user) == [(1,)]


async def test_one_run_that_can_not_be_deleted_does_not_stop_the_others(
    runs: Runs, parts: Parts, cleaning: SchedulerSettings, monkeypatch: pytest.MonkeyPatch
) -> None:
    broken, other = await succeeded(runs, parts), await succeeded(runs, parts)
    await age(runs, 92, broken)
    await age(runs, 91, other)

    async def delete(session: Any, run_id: UUID, keep: Any) -> int:
        if str(run_id) == broken:
            raise RuntimeError
        return await delete_chain(session, run_id, keep)

    monkeypatch.setattr(retention, "delete_chain", delete)
    job = Retention()
    failures = 0
    while True:
        try:
            if not await job.delete_some(runs.database, cleaning):
                break
        except RuntimeError:
            failures += 1
    assert failures == 1
    assert await left(runs, broken, other) == [True, False]


@pytest.mark.parametrize("enabled", [False, True])
async def test_the_scheduler_deletes_only_if_it_is_switched_on(
    runs: Runs,
    parts: Parts,
    cleaning: SchedulerSettings,
    caplog: pytest.LogCaptureFixture,
    enabled: bool,
) -> None:
    run_id = await succeeded(runs, parts)
    await age(runs, 91, run_id)
    assert not SchedulerSettings.model_fields["retention_enabled"].default
    caplog.set_level(logging.INFO, "flowforge_scheduler")
    stopping = asyncio.Event()
    changed = cleaning.model_copy(update={"retention_enabled": enabled})
    working = asyncio.create_task(run_scheduler(changed, stopping))
    if enabled:

        async def reported() -> bool:
            return any("Old data deleted" in record.message for record in caplog.records)

        await runs.wait(reported)
    else:
        await asyncio.sleep(1)
    stopping.set()
    await working
    assert await left(runs, run_id) == [not enabled]


# Removing the data of a run


async def test_the_data_of_a_run_is_removed(
    runs: Runs, parts: Parts, cleaning: SchedulerSettings
) -> None:
    body, given = chain(2), key()
    created = await create(runs.api, body)
    await publish(runs.api, created)
    path, wanted = f"/workflows/{created['id']}/runs", {"input": {"secret": "sk-synthetic"}}
    run_id = (await runs.api.post(path, json=wanted, headers=given)).json()["id"]
    refused = await runs.api.post(f"/runs/{run_id}/empty")
    assert (refused.status_code, refused.json()["error"]["code"]) == (409, "run_not_finished")
    assert await play(runs, parts, run_id) == "succeeded"
    before = await runs.api.get(f"/runs/{run_id}/events")

    answer = await runs.api.post(f"/runs/{run_id}/empty")
    assert answer.status_code == 200, answer.text
    emptied = answer.json()
    assert (emptied["input"], emptied["state"]) == ({}, "succeeded")
    assert emptied["emptied_at"]
    assert (await runs.api.post(f"/runs/{run_id}/empty")).json() == emptied, "once is enough"
    assert set((await runs.outputs(run_id)).values()) == {None}
    step = await runs.step(run_id, "s00001")
    assert [data["text"] for data in (*step["inputs"], *step["outputs"])] == ["null", "null"]
    assert (await runs.api.get(f"/runs/{run_id}/events")).json() == before.json()
    for table, name in TABLES.items():
        found = await runs.rows(
            f"SELECT count(*) FROM {table} one WHERE {name} = :id AND one::text LIKE '%synthetic%'",  # noqa: S608
            id=UUID(run_id),
        )
        assert found == [(0,)], table
    # The same request again still finds its run, although nobody can compare the input.
    again = await runs.api.post(path, json=wanted, headers=given)
    assert (again.status_code, again.json()["id"]) == (200, run_id)
    assert (await runs.api.post(f"/runs/{uuid4()}/empty")).status_code == 404


async def test_the_whole_chain_is_emptied_and_never_goes_on(runs: Runs, parts: Parts) -> None:
    body = workflow(node("load"), call("send", BAD, BAD), edges=["start load", "load send"])
    first = await runs.submit(body, {"secret": "sk-synthetic"})
    assert await play(runs, parts, first) == "failed"
    second = (await runs.api.post(f"/runs/{first}/recovery", json={})).json()["id"]
    refused = await runs.api.post(f"/runs/{first}/empty")
    assert refused.json()["error"]["code"] == "run_not_finished", "the second needs its results"
    assert await play(runs, parts, second) == "failed"

    assert (await runs.api.post(f"/runs/{first}/empty")).status_code == 200
    for one in (first, second):
        described = await runs.read(one)
        assert described["input"] == {}
        assert described["emptied_at"]
        assert "synthetic" not in json.dumps(await runs.outputs(one))
    answer = await runs.api.post(f"/runs/{second}/recovery", json={})
    assert (answer.status_code, answer.json()["error"]["code"]) == (409, "run_emptied")
    shown = (await runs.api.get(f"/failures/{second}")).json()["recovery"]
    assert (shown["possible"], shown["obstacle"]) == (False, "run_emptied")


async def test_continuing_waits_for_the_removal(runs: Runs, parts: Parts, outside: Outside) -> None:
    run_id = await runs.submit(workflow(call("send", BAD), edges=["start send"]))
    assert await play(runs, parts, run_id) == "failed"
    async with using(runs, run_id) as connection:
        waiting = await queued(runs, runs.api.post(f"/runs/{run_id}/recovery", json={}))
        await connection.execute(
            text("UPDATE runs SET emptied_at = now() WHERE id = :id"), {"id": UUID(run_id)}
        )
    assert (await waiting).json()["error"]["code"] == "run_emptied"
