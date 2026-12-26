"""The list of failures, all attempts of a step, and the reviews, with a real PostgreSQL.

The failures are real: the parts of the engine execute nodes that fail as they are told.
"""

import asyncio
import json
import logging
from typing import Any
from uuid import UUID, uuid4

import pytest
from engines import Parts, Runs, copy_run, expire, hide_type, node, play, workflow
from helpers import create, match, pages, publish, start
from httpx import AsyncClient
from nodes import Outside, call

from flowforge_core.retries import FinalReason
from flowforge_engine.config import EngineSettings
from flowforge_engine.handlers import BUILTIN_HANDLERS

pytestmark = pytest.mark.usefixtures("nothing_remains", "retries_enabled")

OPEN = {"status": "open", "note": "", "updated_at": None}
BUSY = "service_failed"
RETRIED: dict[str, Any] = {"max_retries": 1}


@pytest.fixture
def parts(runs: Runs, engine_settings: EngineSettings, outside: Outside) -> Parts:
    settings = engine_settings.model_copy(update={"engine_lease_seconds": 60})
    return Parts(runs.database, settings, {**BUILTIN_HANDLERS, **outside.handlers()})


async def failures(runs: Runs, **query: Any) -> list[dict[str, Any]]:
    return await pages(runs.api, "/failures", **query)


async def ids(runs: Runs, **query: Any) -> list[str]:
    return [failure["run_id"] for failure in await failures(runs, **query)]


async def failure(runs: Runs, run_id: str) -> dict[str, Any]:
    response = await runs.api.get(f"/failures/{run_id}")
    assert response.status_code == 200, response.text
    return dict(response.json())


async def review(api: AsyncClient, run_id: str, **body: Any) -> dict[str, Any]:
    response = await api.put(f"/failures/{run_id}/review", json=body)
    assert response.status_code == 200, response.text
    return dict(response.json())


async def failed(runs: Runs, parts: Parts, *starts: str, **options: Any) -> str:
    """A run whose step "send" does what is said, until it has failed for good."""
    body = workflow(call("send", *starts, **options), edges=["start send"])
    run_id = await runs.submit(body)
    assert await play(runs, parts, run_id) == "failed"
    return run_id


async def time_exhausted(runs: Runs, parts: Parts) -> str:
    run_id = await runs.submit(
        workflow(
            call("send", BUSY, BUSY, max_retries=3, give_up_after_seconds=60), edges=["start send"]
        )
    )
    while not await runs.rows("SELECT 1 FROM steps WHERE state = 'waiting'"):
        await parts.orchestrator.work()
        await parts.worker._handle(await parts.claim())
    await runs.rows("UPDATE step_attempts SET started_at = now() - interval '1 h'")
    assert await play(runs, parts, run_id) == "failed"
    return run_id


async def losses_exhausted(runs: Runs, parts: Parts) -> str:
    run_id = await runs.submit(workflow(call("send"), edges=["start send"]))
    await parts.orchestrator.start_next_run()
    await parts.complete("start")
    for _ in range(3):
        await parts.claim()
        await expire(runs)
        assert await parts.orchestrator.end_next_lost_attempt()
    assert await runs.finish(run_id) == "failed"
    return run_id


async def two_steps_failed(runs: Runs, parts: Parts) -> str:
    """The second one would have been tried again, if the first one hadn't ended the run."""
    names = ("refused", "busy")
    nodes = (call("refused", "authentication_failed"), call("busy", BUSY, **RETRIED))
    run_id = await runs.submit(workflow(*nodes, edges=["start refused", "start busy"]))
    await parts.orchestrator.start_next_run()
    await parts.complete("start")
    claims = {claim.node: claim for claim in [await parts.claim() for _ in range(2)]}
    for name in names:
        await parts.worker._handle(claims[name])
    assert await runs.finish(run_id) == "failed"
    return run_id


async def deadline_exceeded(runs: Runs, parts: Parts) -> str:
    limits = {"deadline_seconds": 60}
    run_id = await runs.submit(workflow(call("send"), edges=["start send"], limits=limits))
    await parts.orchestrator.start_next_run()
    await runs.rows("UPDATE runs SET deadline_at = now() WHERE deadline_at IS NOT NULL")
    assert await parts.orchestrator.expire_next_run()
    assert await runs.finish(run_id) == "failed"
    return run_id


async def test_every_kind_of_failure(runs: Runs, parts: Parts) -> None:
    """T-3 and more: each run that failed is in the list, with the reason of each step."""
    made = {
        "permanent": await failed(runs, parts, "authentication_failed", **RETRIED),
        "not_in_policy": await failed(runs, parts, BUSY),
        "outcome_unknown": await failed(runs, parts, BUSY, kind="charge", **RETRIED),
        "retries_exhausted": await failed(runs, parts, BUSY, "rate_limited", **RETRIED),
        "time_exhausted": await time_exhausted(runs, parts),
        "losses_exhausted": await losses_exhausted(runs, parts),
        "run_already_failed": await two_steps_failed(runs, parts),
        "deadline_exceeded": await deadline_exceeded(runs, parts),
    }
    assert set(made) == {*FinalReason, "deadline_exceeded"}, "a new reason needs an example here"
    # The latest first, on however many pages.
    assert await ids(runs) == list(reversed(made.values()))
    assert await ids(runs, limit=3) == list(reversed(made.values()))
    full = await runs.api.get("/failures", params={"limit": len(made)})
    assert full.json()["next_cursor"] is None, "there is nothing after a page that is just full"

    found = {name: await failure(runs, run_id) for name, run_id in made.items()}
    listed = [{k: v for k, v in shown.items() if k != "recovery"} for shown in found.values()]
    assert await failures(runs) == list(reversed(listed))
    steps = {
        name: [
            (s["node_id"], s["attempts"], s["retries"], s["lost_attempts"], s["reason"])
            for s in shown["failed_steps"]
        ]
        for name, shown in found.items()
    }
    assert steps == {
        "permanent": [("send", 1, 0, 0, "permanent")],
        "not_in_policy": [("send", 1, 0, 0, "not_in_policy")],
        "outcome_unknown": [("send", 1, 0, 0, "outcome_unknown")],
        "retries_exhausted": [("send", 2, 1, 0, "retries_exhausted")],
        "time_exhausted": [("send", 2, 1, 0, "time_exhausted")],
        "losses_exhausted": [("send", 3, 0, 2, "losses_exhausted")],
        "run_already_failed": [
            ("refused", 1, 0, 0, "permanent"),
            ("busy", 1, 0, 0, "run_already_failed"),
        ],
        "deadline_exceeded": [],
    }
    for name, shown in found.items():
        run = await runs.read(made[name])
        assert shown["failed_at"] == run["finished_at"]
        assert shown["error_code"] == run["error_code"]
        assert shown["failed_step_count"] == len(shown["failed_steps"])
        for field in ("workflow_id", "workflow_version", "workflow_name"):
            assert shown[field] == run[field]
        for step in shown["failed_steps"]:
            saved = await runs.step(made[name], step["node_id"])
            assert {k: step[k] for k in ("name", "type")} == {k: saved[k] for k in ("name", "type")}
            assert step["error"] == saved["last_attempt"]["error"]
        # What the interface needs in order to find this one again.
        with_reason = {made[name]} | (
            {made["run_already_failed"]} if name == "permanent" else set()
        )
        assert set(await ids(runs, reason=name)) == with_reason
    assert found["deadline_exceeded"]["error_code"] == "deadline_exceeded"


async def test_only_failed_runs_are_failures(runs: Runs, parts: Parts) -> None:
    body = workflow(node("one"), edges=["start one"])
    succeeded = await runs.submit(body)
    assert await play(runs, parts, succeeded) == "succeeded"
    cancelled = await runs.submit(body)
    assert (await runs.api.post(f"/runs/{cancelled}/cancel")).status_code == 200
    # A step of this one has failed for good, but another one is still in progress.
    nodes = (call("bad", "authentication_failed"), call("slow"))
    ending = await runs.submit(workflow(*nodes, edges=["start bad", "start slow"]))
    await parts.orchestrator.start_next_run()
    await parts.complete("start")
    claims = {claim.node: claim for claim in [await parts.claim() for _ in range(2)]}
    await parts.worker._handle(claims["bad"])
    assert (await runs.step(ending, "bad"))["state"] == "failed"
    pending = await runs.submit(body)
    states = [(await runs.read(run_id))["state"] for run_id in (ending, pending)]
    assert states == ["running", "pending"]

    assert await failures(runs) == []
    for run_id in (succeeded, cancelled, ending, pending, str(uuid4())):
        for response in (
            await runs.api.get(f"/failures/{run_id}"),
            await runs.api.put(f"/failures/{run_id}/review", json={"status": "resolved"}),
        ):
            assert response.status_code == 404
            assert response.json()["error"]["code"] == "failure_not_found"
    assert await runs.rows("SELECT * FROM run_reviews") == []
    # As soon as that one has ended as well, the run is a failure.
    await parts.worker._handle(claims["slow"])
    assert await ids(runs) == [ending]


async def test_a_reason_and_a_code_belong_to_the_same_step(runs: Runs, parts: Parts) -> None:
    """A run is found once, however many of its steps fit."""
    run_id = await two_steps_failed(runs, parts)
    other = await failed(runs, parts, BUSY)
    refused = "authentication_failed"
    assert await ids(runs, code=BUSY) == [other, run_id]
    assert await ids(runs, code=refused) == [run_id]
    assert await ids(runs, reason="permanent", code=refused) == [run_id]
    assert await ids(runs, reason="run_already_failed", code=BUSY) == [run_id]
    assert await ids(runs, reason="permanent", code=BUSY) == []
    assert await ids(runs, code="timeout") == []
    # Two steps with the same code.
    await runs.rows("UPDATE step_attempts SET error_code = 'timeout' WHERE error_code IS NOT NULL")
    assert await ids(runs, code="timeout") == [other, run_id]


async def test_only_the_last_attempt_has_the_code_of_the_failure(runs: Runs, parts: Parts) -> None:
    run_id = await failed(runs, parts, BUSY, "rate_limited", **RETRIED)
    assert await ids(runs, code="rate_limited") == [run_id]
    assert await ids(runs, code=BUSY) == []


async def test_a_deadline_and_a_failed_step(runs: Runs, parts: Parts) -> None:
    """The step failed first, and the other one took too long to end."""
    nodes = (call("bad", "authentication_failed"), call("slow"))
    edges = ["start bad", "start slow"]
    run_id = await runs.submit(workflow(*nodes, edges=edges, limits={"deadline_seconds": 60}))
    await parts.orchestrator.start_next_run()
    await parts.complete("start")
    claims = {claim.node: claim for claim in [await parts.claim() for _ in range(2)]}
    await parts.worker._handle(claims["bad"])
    await runs.rows("UPDATE runs SET deadline_at = now()")
    assert await parts.orchestrator.expire_next_run()
    shown = await failure(runs, run_id)
    assert shown["error_code"] == "deadline_exceeded"
    assert [step["node_id"] for step in shown["failed_steps"]] == ["bad"]
    refused = "authentication_failed"
    for query in ({"reason": "permanent"}, {"reason": "deadline_exceeded", "code": refused}):
        assert await ids(runs, **query) == [run_id]
    assert await ids(runs, reason="deadline_exceeded", code="timeout") == []


async def test_failures_of_one_workflow(runs: Runs, parts: Parts) -> None:
    first, second = [await failed(runs, parts, BUSY) for _ in range(2)]
    workflow_id = (await runs.read(first))["workflow_id"]
    assert await ids(runs, workflow_id=workflow_id) == [first]
    assert await ids(runs) == [second, first]
    assert await ids(runs, workflow_id=str(uuid4())) == []


async def test_failures_of_two_versions(runs: Runs, parts: Parts) -> None:
    """Each has the names of the version that ran."""
    made = []
    saved = await create(runs.api, workflow(call("send", BUSY), edges=["start send"]))
    path = f"/workflows/{saved['id']}"
    for version, name in enumerate(("Old", "New"), 1):
        body = workflow(call("send", BUSY) | {"name": f"{name} step"}, edges=["start send"])
        changed = await runs.api.patch(
            path, json=body | {"name": name}, headers=match(saved["revision"])
        )
        assert changed.status_code == 200, changed.text
        await publish(runs.api, changed.json())
        saved = (await runs.api.get(path)).json()
        run_id = (await start(runs.api, saved["id"]))["id"]
        assert await play(runs, parts, run_id) == "failed"
        made.append((run_id, version, name, f"{name} step"))
    found = [
        (f["run_id"], f["workflow_version"], f["workflow_name"], f["failed_steps"][0]["name"])
        for f in await failures(runs)
    ]
    assert found == made[::-1]


async def test_runs_that_failed_at_the_same_moment(runs: Runs, parts: Parts) -> None:
    """No page repeats one or leaves one out."""
    made = {await failed(runs, parts, BUSY) for _ in range(5)}
    await runs.rows("UPDATE runs SET finished_at = '2026-12-01T10:00:00.123456Z'")
    for limit in (1, 2, 5, 100):
        found = await ids(runs, limit=limit)
        assert found == sorted(made, key=UUID, reverse=True)


async def test_very_many_failed_steps(runs: Runs, parts: Parts) -> None:
    """The first twenty are shown, in the order in which they failed, and the real number."""
    names = [f"s{number:02}" for number in range(25)]
    nodes = [call(name, BUSY) for name in names]
    small = await failed(runs, parts, BUSY)
    run_id = await runs.submit(workflow(*nodes, edges=[f"start {name}" for name in names]))
    await parts.orchestrator.start_next_run()
    await parts.complete("start")
    claims = [await parts.claim() for _ in names]
    claims.sort(key=lambda claim: claim.node, reverse=True)
    for claim in claims:
        await parts.worker._handle(claim)
    many, one = await failures(runs)
    assert (many["run_id"], one["run_id"]) == (run_id, small)
    assert (many["failed_step_count"], one["failed_step_count"]) == (25, 1)
    assert [step["node_id"] for step in many["failed_steps"]] == names[:4:-1]
    await runs.rows("UPDATE step_attempts SET finished_at = '2026-12-01T10:00:00Z'")
    same_moment = (await failure(runs, run_id))["failed_steps"]
    assert [step["node_id"] for step in same_moment] == names[:20]


async def test_failures_from_before_the_reasons_were_saved(runs: Runs, parts: Parts) -> None:
    """The reason is missing, and nobody guesses it."""
    run_id = await failed(runs, parts, BUSY)
    await runs.rows("UPDATE step_attempts SET final_reason = NULL")
    ((step,),) = [shown["failed_steps"] for shown in await failures(runs)]
    assert step["reason"] is None
    assert step["error"]["code"] == BUSY
    for reason in FinalReason:
        assert await ids(runs, reason=reason) == []
    assert await ids(runs, code=BUSY) == [run_id]


async def test_postgresql_knows_which_codes_and_reasons_belong_together(
    runs: Runs, parts: Parts
) -> None:
    """Otherwise a frequent pair is slow: docs/benchmarks/phase-2c3.md#a-code-and-a-reason."""
    for run_id in (
        await failed(runs, parts, BUSY),
        await failed(runs, parts, "authentication_failed"),
    ):
        await copy_run(runs, run_id, 999)
    await runs.rows("ANALYZE step_attempts")
    for code, reason, least, most in (
        (BUSY, "not_in_policy", 900, 1_100),
        ("authentication_failed", "not_in_policy", 0, 100),
    ):
        plan = await runs.rows(
            "EXPLAIN (FORMAT JSON) SELECT FROM step_attempts WHERE outcome = 'failed' "
            f"AND error_code = '{code}' AND final_reason = '{reason}'"
        )
        assert least <= plan[0][0][0]["Plan"]["Plan Rows"] <= most


async def test_a_release_that_does_not_know_the_node(runs: Runs, parts: Parts) -> None:
    run_id = await failed(runs, parts, BUSY)
    await hide_type(runs, run_id, "replace(definition::text, 'test.call', 'test.gone')")
    (step,) = (await failure(runs, run_id))["failed_steps"]
    assert (step["name"], step["type"]) == ("send", "test.gone")


@pytest.mark.parametrize(
    ("query", "field"),
    [
        ({"reason": "unknown"}, "reason"),
        ({"code": "deadline_exceeded"}, "code"),
        ({"review": "new"}, "review"),
        ({"workflow_id": "1"}, "workflow_id"),
        ({"limit": 101}, "limit"),
        ({"cursor": "x"}, "cursor"),
    ],
)
async def test_what_a_list_refuses(runs: Runs, query: dict[str, Any], field: str) -> None:
    response = await runs.api.get("/failures", params=query)
    assert response.status_code == 422
    fields = response.json()["error"]["fields"]
    assert all(problem.startswith(f"query.{field}") for problem in fields), fields


# Reviews

EVERYTHING = """
    SELECT (SELECT string_agg(t::text, ' ' ORDER BY t::text) FROM {} t)
"""
TABLES = ("runs", "steps", "step_attempts", "step_outputs", "run_events")


async def saved(runs: Runs) -> list[Any]:
    return [await runs.rows(EVERYTHING.format(table)) for table in TABLES]


async def test_a_failure_is_reviewed(runs: Runs, parts: Parts) -> None:
    first, second = [await failed(runs, parts, BUSY) for _ in range(2)]
    before = await saved(runs)
    assert (await failure(runs, first))["review"] == OPEN
    assert await ids(runs, review="open") == [second, first]

    note = "Asked the provider.\nThey answer on Monday. \N{WARNING SIGN}"
    looked_at = await review(runs.api, first, status="investigating", note=note)
    assert (looked_at["status"], looked_at["note"]) == ("investigating", note)
    assert (await failure(runs, first))["review"] == looked_at
    assert {f["run_id"]: f["review"] for f in await failures(runs)} == {
        first: looked_at,
        second: OPEN,
    }
    assert await ids(runs, review="investigating") == [first]
    assert await ids(runs, review="open") == [second]

    # The whole review is replaced, also the note.
    done = await review(runs.api, first, status="resolved")
    assert (done["status"], done["note"]) == ("resolved", "")
    assert done["updated_at"] > looked_at["updated_at"]
    assert await ids(runs, review="investigating") == []
    await review(runs.api, second, status="ignored", note="Known.")
    assert await ids(runs, review="resolved", code=BUSY) == [first]
    assert await ids(runs, review="ignored") == [second]
    assert await ids(runs, review="open") == []

    for _ in range(2):  # Also if there is nothing to remove.
        assert await review(runs.api, first, status="open") == OPEN
        assert (await failure(runs, first))["review"] == OPEN
    assert await runs.rows("SELECT status, note FROM run_reviews") == [("ignored", "Known.")]
    assert await saved(runs) == before, "a review has changed a run"
    # Nothing starts again, whatever anybody writes.
    assert not await parts.orchestrator.work()
    assert await parts.next_claim() is None


JSON = {"Content-Type": "application/json"}
LONGEST = "\N{GRINNING FACE}" * 2_000


@pytest.mark.parametrize(
    ("body", "status", "expected"),
    [
        ({"status": "done"}, 422, "body.status"),
        ({"note": "x"}, 422, "body.status"),
        ({"status": "resolved", "note": LONGEST + "x"}, 422, "body.note"),
        ({"status": "resolved", "note": "secret\0"}, 422, "body.note"),
        ({"status": "resolved", "note": "secret\ud800"}, 422, "body"),
        ({"status": "resolved", "note": None}, 422, "body.note"),
        ({"status": "resolved", "by": "secret"}, 422, "body.by"),
        ({"status": "open", "note": "secret"}, 422, "note_not_allowed"),
        ({"status": "resolved", "note": "secret" * 10_000}, 413, "content_too_large"),
        ([], 422, "invalid_format"),
    ],
)
async def test_what_a_review_refuses(  # noqa: PLR0913, PLR0917 - the parts of the example
    runs: Runs,
    parts: Parts,
    caplog: pytest.LogCaptureFixture,
    body: Any,
    status: int,
    expected: str,
) -> None:
    run_id = await failed(runs, parts, BUSY)
    kept = await review(runs.api, run_id, status="investigating", note="Kept.")
    path = f"/failures/{run_id}/review"
    with caplog.at_level(logging.DEBUG, logger="flowforge_api"):
        # As ASCII, because half a character can only arrive as an escape sequence.
        response = await runs.api.put(path, content=json.dumps(body), headers=JSON)
    assert response.status_code == status, response.text
    error = response.json()["error"]
    assert expected in (error["code"], *(f.partition(":")[0] for f in error.get("fields", [])))
    assert "secret" not in response.text + caplog.text
    assert (await failure(runs, run_id))["review"] == kept


async def test_the_longest_note(runs: Runs, parts: Parts) -> None:
    """Characters count, not bytes, for the API and for PostgreSQL."""
    run_id = await failed(runs, parts, BUSY)
    written = await review(runs.api, run_id, status="ignored", note=LONGEST)
    assert written["note"] == LONGEST
    assert (await failure(runs, run_id))["review"] == written


async def test_a_review_needs_json(runs: Runs, parts: Parts) -> None:
    """Otherwise another website could send one from the browser of a user."""
    run_id = await failed(runs, parts, BUSY)
    response = await runs.api.put(
        f"/failures/{run_id}/review",
        content='{"status": "ignored"}',
        headers={"Content-Type": "text/plain"},
    )
    assert response.status_code == 415
    assert (await failure(runs, run_id))["review"] == OPEN


async def test_several_people_review_at_the_same_time(runs: Runs, parts: Parts) -> None:
    """Every request succeeds, and one of them is what remains."""
    run_id = await failed(runs, parts, BUSY)
    wanted = [
        {"status": status, "note": "" if status == "open" else f"{status} {number}"}
        for number in range(8)
        for status in ("open", "investigating", "resolved")
    ]
    written = await asyncio.gather(*(review(runs.api, run_id, **body) for body in wanted))
    assert [{k: v for k, v in one.items() if k != "updated_at"} for one in written] == wanted
    assert (await failure(runs, run_id))["review"] in written


async def test_a_review_that_cannot_be_saved(
    runs: Runs,
    parts: Parts,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The answer says so, and the note is in no log."""
    run_id = await failed(runs, parts, BUSY)
    app: Any = runs.api._transport.app  # type: ignore[attr-defined]
    quick = app.state.settings.model_copy(update={"database_timeout_seconds": 0.3})
    monkeypatch.setattr(app.state, "settings", quick)
    async with runs.database.begin() as connection:
        await connection.exec_driver_sql("LOCK TABLE run_reviews IN ACCESS EXCLUSIVE MODE")
        response = await runs.api.put(
            f"/failures/{run_id}/review", json={"status": "ignored", "note": "private"}
        )
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "database_unavailable"
    assert "PostgreSQL did not answer" in caplog.text
    assert "private" not in response.text + caplog.text
    assert (await failure(runs, run_id))["review"] == OPEN


# Attempts


async def test_all_attempts_of_a_step(runs: Runs, parts: Parts) -> None:
    """The step itself shows only the newest twenty."""
    run_id = await failed(runs, parts, BUSY, BUSY, "rate_limited", max_retries=2)
    path = f"/runs/{run_id}/steps/send"
    attempts = await pages(runs.api, f"{path}/attempts")
    assert attempts == (await runs.step(run_id, "send"))["attempts"]
    assert [(a["attempt"], a["outcome"], a["reason"]) for a in attempts] == [
        (3, "failed", "retries_exhausted"),
        (2, "retry_scheduled", None),
        (1, "retry_scheduled", None),
    ]
    assert [a["error"]["code"] for a in attempts] == ["rate_limited", BUSY, BUSY]
    await runs.rows(
        "INSERT INTO step_attempts SELECT copy.* FROM step_attempts one, generate_series(4, 30) n, "
        "LATERAL jsonb_populate_record(one, jsonb_build_object('attempt', n)) copy "
        "WHERE one.node_id = 'send' AND one.attempt = 1"
    )
    for limit in (7, 30, 100):
        found = await pages(runs.api, f"{path}/attempts", limit=limit)
        assert [a["attempt"] for a in found] == list(range(30, 0, -1))
    full = await runs.api.get(f"{path}/attempts", params={"limit": 30})
    assert full.json()["next_cursor"] is None
    assert len((await runs.step(run_id, "send"))["attempts"]) == 20


async def test_attempts_that_do_not_exist(runs: Runs) -> None:
    run_id = await runs.submit(workflow(node("one"), edges=["start one"]))
    assert await pages(runs.api, f"/runs/{run_id}/steps/one/attempts") == []
    for path, code in (
        (f"/runs/{run_id}/steps/ghost/attempts", "step_not_found"),
        (f"/runs/{uuid4()}/steps/one/attempts", "run_not_found"),
    ):
        response = await runs.api.get(path)
        assert (response.status_code, response.json()["error"]["code"]) == (404, code)
    response = await runs.api.get(f"/runs/{run_id}/steps/one/attempts", params={"cursor": "x"})
    assert response.status_code == 422
