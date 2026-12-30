"""Continuing runs that failed or were cancelled, with a real PostgreSQL.

What the nodes did is counted in a file outside FlowForge, under the identity that they were given.
Runs.finish() checks after every run that the events, the attempts and the saved state agree.
"""

import asyncio
import random
from collections import Counter
from collections.abc import Awaitable, Callable
from itertools import pairwise
from typing import Any
from uuid import UUID, uuid4

import pytest
from engines import Parts, Runs, expire, hide_type, node, play, queued, running, workflow
from helpers import match, pages
from httpx import Response
from losses import Losses
from nodes import Outside, call
from outages import Gate
from sqlalchemy import event, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from flowforge_core.recovery import RecoveryError
from flowforge_engine.config import EngineSettings
from flowforge_engine.handlers import BUILTIN_HANDLERS
from flowforge_shared import runs as storage
from flowforge_shared.database import create_engine
from flowforge_shared.runs import load_ended_run

pytestmark = pytest.mark.usefixtures("nothing_remains", "retries_enabled")

BAD, BUSY = "authentication_failed", "service_failed"
TABLES = {
    "runs": "id",
    "steps": "run_id",
    "step_attempts": "run_id",
    "step_outputs": "run_id",
    "run_events": "run_id",
    "run_reviews": "run_id",
}
COUNTS = "SELECT " + ", ".join(  # noqa: S608
    f"(SELECT count(*) FROM {table})"  # noqa: S608
    for table in TABLES
)
WORKER = """
    INSERT INTO workers (id, name, version, node_types, state, capacity, busy, counts, started_at,
        heartbeat_at, expires_at, schema_versions, recovers_runs)
    VALUES (gen_random_uuid(), 'old', '0', '{}', 'healthy', 4, 0, '{}', now(), now(),
        now() + interval '60 s', '{1,2}', :able)
"""


@pytest.fixture
def parts(runs: Runs, engine_settings: EngineSettings, outside: Outside) -> Parts:
    settings = engine_settings.model_copy(update={"engine_lease_seconds": 60})
    return Parts(runs.database, settings, {**BUILTIN_HANDLERS, **outside.handlers()})


async def ask(runs: Runs, run_id: str, *confirm: str) -> Response:
    return await runs.api.post(f"/runs/{run_id}/recovery", json={"confirm": list(confirm)})


async def recover(runs: Runs, run_id: str, *confirm: str) -> str:
    response = await ask(runs, run_id, *confirm)
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


async def preview(runs: Runs, run_id: str) -> dict[str, Any]:
    response = await runs.api.get(f"/runs/{run_id}/recovery")
    assert response.status_code == 200, response.text
    return dict(response.json())


def code(response: Response) -> tuple[int, str]:
    return response.status_code, response.json()["error"]["code"]


async def everything(runs: Runs, run_id: str) -> dict[str, list[tuple[Any, ...]]]:
    """All that is saved of a run, as text."""
    return {
        table: await runs.rows(
            f"SELECT one::text FROM {table} one WHERE {name} = :id ORDER BY 1",  # noqa: S608
            id=UUID(run_id),
        )
        for table, name in TABLES.items()
    }


async def states(runs: Runs, run_id: str) -> dict[str, str]:
    return {name: state for name, (state, _) in (await runs.steps(run_id)).items()}


def line(*nodes: dict[str, Any], **more: Any) -> dict[str, Any]:
    """One step after another."""
    names = ["start", *(described["id"] for described in nodes)]
    edges = [f"{a} {b}" for a, b in pairwise(names)]
    return workflow(*nodes, edges=edges, **more)


async def failed(runs: Runs, parts: Parts, body: dict[str, Any], run_input: Any = None) -> str:
    run_id = await runs.submit(body, run_input)
    assert await play(runs, parts, run_id) == "failed"
    return run_id


async def interrupted(runs: Runs, parts: Parts, kind: str, *, expired: bool) -> str:
    """A run that ended while its step "send" was in progress."""
    limits = {"deadline_seconds": 60}
    run_id = await runs.submit(line(call("send", kind=kind), limits=limits))
    await parts.orchestrator.start_next_run()
    await parts.complete("start")
    assert (await parts.claim()).node == "send"
    if expired:
        await runs.rows("UPDATE runs SET deadline_at = now() WHERE deadline_at IS NOT NULL")
        assert await parts.orchestrator.expire_next_run()
    else:
        assert (await runs.api.post(f"/runs/{run_id}/cancel")).status_code == 200
    assert await runs.finish(run_id) == ("failed" if expired else "cancelled")
    return run_id


# What is taken over


async def test_only_what_did_not_succeed_is_executed(
    runs: Runs, parts: Parts, outside: Outside
) -> None:
    names = ("one", "two", "three")
    body = line(*map(call, names), call("four", BAD), call("five"))
    first = await failed(runs, parts, body, {"order": 7})
    before = await everything(runs, first)
    assert (
        await runs.api.put(f"/failures/{first}/review", json={"status": "investigating"})
    ).is_success
    before["run_reviews"] = (await everything(runs, first))["run_reviews"]

    response = await ask(runs, first)
    created = response.json()
    second = created["id"]
    assert response.status_code == 201
    assert response.headers["Location"] == f"/api/v1/runs/{second}"
    original = await runs.read(first)
    same = ("workflow_id", "workflow_version", "workflow_name", "input")
    assert {name: created[name] for name in same} == {name: original[name] for name in same}
    assert (created["state"], created["started_at"], created["deadline_at"]) == (
        "pending",
        None,
        None,
    )
    links = ("recovers_run_id", "origin_run_id", "recovered_by_run_id")
    assert [created[name] for name in links] == [first, first, None]
    assert [original[name] for name in links] == [None, None, second]
    assert created["step_counts"] == {"reused": 4, "pending": 2}
    assert await runs.read(second) == created

    assert await play(runs, parts, second) == "succeeded"
    assert await runs.steps(second) == {
        "start": ("reused", 0),
        **dict.fromkeys(names, ("reused", 0)),
        "four": ("succeeded", 1),
        "five": ("succeeded", 1),
    }
    # The identity is that of the first run, so a service could recognise the repetition.
    assert outside.starts == {
        **{f"{first}/{name}": 1 for name in (*names, "five")},
        f"{first}/four": 2,
    }
    assert await everything(runs, first) == before, "a run that has ended never changes"
    # No result was copied, and both can be read from the new run.
    assert set(await runs.outputs(second)) == {"four", "five"}
    three, four = await runs.step(second, "three"), await runs.step(second, "four")
    assert (three["reused_from_run_id"], four["reused_from_run_id"]) == (first, None)
    assert three["outputs"] == (await runs.step(first, "three"))["outputs"] != []
    assert three["attempts"] == []
    assert four["inputs"] == (await runs.step(first, "four"))["inputs"] != []


async def test_the_chosen_path_stays(runs: Runs, parts: Parts, outside: Outside) -> None:
    """The branch that was skipped is skipped again, without another decision."""
    check = node("check", "condition", field="vip", operator="equals", value=True)
    nodes = (check, call("yes", BAD), call("no"), call("after"))
    body = workflow(*nodes, edges=["start check", "check:true yes", "check:false no", "no after"])
    first = await failed(runs, parts, body, {"vip": True})
    second = await recover(runs, first)
    expected = {"start": "reused", "check": "reused", "no": "skipped", "after": "skipped"}
    assert await states(runs, second) == {**expected, "yes": "pending"}
    assert await play(runs, parts, second) == "succeeded"
    assert await states(runs, second) == {**expected, "yes": "succeeded"}
    assert outside.starts == {f"{first}/yes": 2}


async def test_parallel_branches_that_succeeded_are_reused(
    runs: Runs, parts: Parts, outside: Outside
) -> None:
    names = [f"b{number}" for number in range(6)]
    nodes = [call(name, *([BAD] if name == "b3" else [])) for name in names]
    edges = [f"start {name}" for name in names] + [f"{name} all" for name in names]
    first = await runs.submit(workflow(*nodes, node("all", "merge"), edges=edges))
    await parts.orchestrator.start_next_run()
    await parts.complete("start")
    claims = {claim.node: claim for claim in [await parts.claim() for _ in names]}
    for name in names:  # All were in progress when one of them failed.
        await parts.worker._handle(claims[name])
    assert await runs.finish(first) == "failed"
    second = await recover(runs, first)
    assert await play(runs, parts, second) == "succeeded"
    assert outside.starts == {f"{first}/{name}": 1 + (name == "b3") for name in names}
    assert set(await runs.outputs(second)) == {"b3", "all"}
    assert len((await runs.step(second, "all"))["inputs"]) == len(names)


async def test_attempts_and_retries_begin_anew(runs: Runs, parts: Parts, outside: Outside) -> None:
    body = line(call("send", *[BUSY] * 5, max_retries=2, initial_delay_seconds=1))
    first = await failed(runs, parts, body)
    second = await recover(runs, first)
    assert await play(runs, parts, second) == "succeeded"
    for run_id, attempts in ((first, 3), (second, 3)):
        step = await runs.step(run_id, "send")
        assert (step["attempt"], step["retries"]) == (attempts, 2)
        assert step["reused_from_run_id"] is None
    assert outside.starts == {f"{first}/send": 6}


async def test_a_chain_always_leads_to_the_run_with_the_result(
    runs: Runs, parts: Parts, outside: Outside
) -> None:
    """The first recovery fails as well, further on. The second one succeeds."""
    first = await failed(runs, parts, line(call("a"), call("b", BAD), call("c", BUSY), call("d")))
    second = await recover(runs, first)
    assert await play(runs, parts, second) == "failed"
    before = [await everything(runs, run_id) for run_id in (first, second)]
    third = await recover(runs, second)
    assert await play(runs, parts, third) == "succeeded"
    steps = {name: await runs.step(third, name) for name in "abcd"}
    assert {name: step["reused_from_run_id"] for name, step in steps.items()} == {
        "a": first, "b": second, "c": None, "d": None,
    }  # fmt: skip
    assert steps["a"]["outputs"] == (await runs.step(first, "a"))["outputs"]
    assert steps["b"]["outputs"] == (await runs.step(second, "b"))["outputs"]
    assert outside.starts == {
        f"{first}/{n}": times for n, times in zip("abcd", (1, 2, 2, 1), strict=True)
    }
    assert [await everything(runs, run_id) for run_id in (first, second)] == before

    # Another request for the first one gives its own recovery, and never a branch.
    for run_id, following in ((first, second), (second, third)):
        again = await ask(runs, run_id)
        assert (again.status_code, again.json()["id"]) == (200, following)
    chain = [third, second, first]
    linked = [(await runs.read(run_id)) for run_id in chain]
    assert [run["recovers_run_id"] for run in linked] == [second, first, None]
    assert [run["origin_run_id"] for run in linked] == [first, first, None]
    other = await runs.submit(line(call("x")))
    for run_id in chain:
        for limit in (1, 50):
            found = await pages(runs.api, "/runs", chain_of=run_id, limit=limit)
            assert [run["id"] for run in found] == chain
    assert [r["id"] for r in await pages(runs.api, "/runs", chain_of=other)] == [other]
    assert await pages(runs.api, "/runs", chain_of=str(uuid4())) == []
    assert (await runs.api.get("/runs", params={"chain_of": "x"})).status_code == 422


async def test_format_1_can_be_continued(runs: Runs, parts: Parts) -> None:
    body = line(
        node("pass"), node("check", "condition", field="n", operator="greater_than", value=3)
    )
    first = await failed(runs, parts, body, {"n": "text"})
    version = (await runs.rows("SELECT definition ->> 'schema_version' FROM workflow_versions"))[-1]
    assert version == ("1",)
    second = await recover(runs, first)
    # The data is the same, so it fails again. That is the answer, and not a repetition for ever.
    assert await play(runs, parts, second) == "failed"
    assert (await runs.steps(second))["pass"] == ("reused", 0)
    assert (await runs.steps(second))["check"] == ("failed", 1)


async def test_a_deadline_begins_anew(runs: Runs, parts: Parts, outside: Outside) -> None:
    first = await interrupted(runs, parts, "call", expired=True)
    assert (await runs.read(first))["error_code"] == "deadline_exceeded"
    second = await recover(runs, first)
    assert (await runs.read(second))["deadline_at"] is None
    await parts.orchestrator.start_next_run()
    run = await runs.read(second)
    assert run["started_at"] < run["deadline_at"]
    left = "SELECT extract(epoch FROM deadline_at - started_at)::int FROM runs WHERE id = :id"
    assert await runs.rows(left, id=UUID(second)) == [(60,)]
    assert await play(runs, parts, second) == "succeeded"
    # The first start isn't in the file, because this test only claimed the step.
    assert outside.starts == {f"{first}/send": 1}


@pytest.mark.parametrize("started", [False, True])
async def test_a_recovery_run_that_is_cancelled_at_once(
    runs: Runs, parts: Parts, outside: Outside, *, started: bool
) -> None:
    """Reused and skipped steps are saved from the beginning, so that nothing has a gap."""
    check = node("check", "condition", field="vip", operator="equals", value=True)
    nodes = (check, call("yes", BAD), call("no"), call("after"))
    body = workflow(*nodes, edges=["start check", "check:true yes", "check:false no", "yes after"])
    first = await failed(runs, parts, body, {"vip": True})
    second = await recover(runs, first)
    if started:
        assert await parts.orchestrator.start_next_run()
    cancelled = await runs.api.post(f"/runs/{second}/cancel")
    assert cancelled.json()["state"] == "cancelled"
    assert await runs.finish(second) == "cancelled"
    assert await states(runs, second) == {
        "start": "reused", "check": "reused", "yes": "cancelled", "no": "skipped",
        "after": "cancelled",
    }  # fmt: skip
    third = await recover(runs, second)
    assert await play(runs, parts, third) == "succeeded"
    assert (await runs.step(third, "check"))["reused_from_run_id"] == first
    assert outside.starts == {f"{first}/yes": 2, f"{first}/after": 1}


@pytest.mark.parametrize("seed", range(12))
async def test_random_workflows(runs: Runs, parts: Parts, outside: Outside, seed: int) -> None:
    """Continued until they succeed, however often. No step that succeeded ever starts again."""
    chance = random.Random(seed)  # noqa: S311 - not for security
    names = [f"n{number}" for number in range(chance.randint(4, 12))]
    nodes, edges = [], []
    for place, name in enumerate(names):
        starts = [BAD] * chance.choice([0, 0, 1, 2])
        if chance.random() < 0.25:
            path = {"field": "vip", "operator": "equals", "value": chance.random() < 0.5}
            # It passes on what it gets, so a condition always comes directly after the start.
            nodes.append(node(name, "condition", **path))
            edges.append(f"start {name}")
            continue
        nodes.append(call(name, *starts))
        before = chance.choice(["start", *names[:place]])
        kind = next((n["type"] for n in nodes if n["id"] == before), "")
        port = f":{chance.choice(['true', 'false'])}" if kind == "core.condition" else ""
        edges.append(f"{before}{port} {name}")
    run_id = first = await runs.submit(workflow(*nodes, edges=edges), {"vip": True})
    chain = [first]
    while await play(runs, parts, run_id) == "failed":
        run_id = await recover(runs, run_id)
        chain.append(run_id)
        assert len(chain) < 40
    final = await states(runs, run_id)
    assert set(final.values()) <= {"succeeded", "reused", "skipped"}
    successes = Counter[str]()
    for one in chain:
        assert (await states(runs, one)).keys() == final.keys()
        successes.update(n for n, s in (await states(runs, one)).items() if s == "succeeded")
    assert set(successes.values()) == {1}, "a step has succeeded twice"
    assert set(successes) == {name for name, state in final.items() if state != "skipped"}
    for described in nodes:
        if described["type"] == "test.call":
            failures = len(described["settings"]["starts"])
            expected = failures + 1 if described["id"] in successes else 0
            assert outside.of(first, described["id"]) == expected


# What needs a confirmation


async def nothing_happens(runs: Runs, action: Callable[[], Awaitable[Response]]) -> Response:
    before = await runs.rows(COUNTS)
    response = await action()
    assert await runs.rows(COUNTS) == before, "something was saved"
    return response


async def test_an_unknown_effect_has_to_be_confirmed(
    runs: Runs, parts: Parts, outside: Outside
) -> None:
    nodes = (call("a"), call("pay", BUSY, kind="charge"), call("mail", "break", kind="charge"))
    edges = ["start a", "a pay", "a mail"]
    first = await runs.submit(workflow(*nodes, edges=edges))
    await parts.orchestrator.start_next_run()
    await parts.complete("start", "a")
    for claim in [await parts.claim() for _ in range(2)]:
        await parts.worker._handle(claim)
    assert await runs.finish(first) == "failed"
    shown = await preview(runs, first)
    assert (shown["possible"], shown["obstacle"]) == (True, None)
    assert set(shown["needs_confirmation"]) == {"mail", "pay"}
    assert [s["cause"] for s in shown["doubtful_steps"]] == ["failed", "failed"]
    started = outside.starts

    confirmed: tuple[str, ...]
    for confirmed, missing in (((), {"mail", "pay"}), (("pay",), {"mail"})):
        response = await nothing_happens(runs, lambda c=confirmed: ask(runs, first, *c))  # type: ignore[misc]
        assert code(response) == (409, "confirmation_required")
        assert set(response.json()["error"]["nodes"]) == missing
    for confirmed in (("pay", "mail", "a"), ("pay", "mail", "ghost"), ("start",)):
        response = await nothing_happens(runs, lambda c=confirmed: ask(runs, first, *c))  # type: ignore[misc]
        assert code(response) == (422, "unprocessable_content")
        assert "ghost" not in response.text
    await parts.orchestrator.work()
    assert await parts.next_claim() is None
    assert outside.starts == started, "nothing was executed"

    second = await recover(runs, first, "pay", "mail")
    assert await play(runs, parts, second) == "succeeded"
    assert outside.starts == {f"{first}/a": 1, f"{first}/pay": 2, f"{first}/mail": 2}


@pytest.mark.parametrize("expired", [False, True])
async def test_a_step_that_was_interrupted(runs: Runs, parts: Parts, *, expired: bool) -> None:
    """Nobody was told how it ended. Only a step without effects is simply executed again."""
    doubtful = await interrupted(runs, parts, "charge", expired=expired)
    response = await nothing_happens(runs, lambda: ask(runs, doubtful))
    assert code(response) == (409, "confirmation_required")
    assert response.json()["error"]["nodes"] == ["send"]
    ((shown),) = (await preview(runs, doubtful))["doubtful_steps"]
    assert shown == {
        "node_id": "send",
        "name": "send",
        "type": "test.charge",
        "cause": "interrupted",
    }
    assert await play(runs, parts, await recover(runs, doubtful, "send")) == "succeeded"

    harmless = await interrupted(runs, parts, "call", expired=expired)
    assert code(await ask(runs, harmless, "send")) == (422, "unprocessable_content")
    assert await play(runs, parts, await recover(runs, harmless)) == "succeeded"


async def test_a_refusal_needs_no_confirmation(runs: Runs, parts: Parts) -> None:
    """The service has said that it did nothing."""
    first = await failed(runs, parts, line(call("pay", "rate_limited", kind="charge")))
    assert (await preview(runs, first))["needs_confirmation"] == []
    assert await play(runs, parts, await recover(runs, first)) == "succeeded"


async def test_a_worker_that_was_lost_leaves_a_doubt(runs: Runs, parts: Parts) -> None:
    first = await runs.submit(line(call("pay", kind="charge")))
    await parts.orchestrator.start_next_run()
    await parts.complete("start")
    lost = await parts.claim()
    await expire(runs)
    assert await parts.orchestrator.end_next_lost_attempt()
    assert await runs.finish(first) == "failed"
    assert (await ask(runs, first)).json()["error"]["nodes"] == ["pay"]
    second = await recover(runs, first, "pay")
    # What the lost worker still reports is for the old run, and changes neither.
    await parts.worker._handle(lost)
    assert await play(runs, parts, second) == "succeeded"
    assert (await runs.step(first, "pay"))["state"] == "failed"
    # Its handler has run again, under the same identity. That one counts.
    assert (await runs.outputs(second))["pay"] == {"start": 2}


async def test_a_doubt_is_asked_about_only_once(runs: Runs, parts: Parts) -> None:
    """It concerns the run directly before. That was confirmed, and then never started the step."""
    first = await failed(runs, parts, line(call("pay", BUSY, kind="charge")))
    second = await recover(runs, first, "pay")
    assert (await runs.api.post(f"/runs/{second}/cancel")).is_success
    assert (await preview(runs, second))["needs_confirmation"] == []
    assert await play(runs, parts, await recover(runs, second)) == "succeeded"


@pytest.mark.parametrize(
    "body",
    [
        b"", b"[]", b"{", b'{"confirm": null}', b'{"confirm": "pay"}', b'{"confirm": [1]}',
        b'{"confirm": [""]}', b'{"confirm": [], "force": true}', b'{"confirm": [], "confirm": []}',
    ],
)  # fmt: skip
async def test_a_request_that_makes_no_sense(runs: Runs, parts: Parts, body: bytes) -> None:
    first = await failed(runs, parts, line(call("a", BAD)))
    url, headers = f"/runs/{first}/recovery", {"Content-Type": "application/json"}
    response = await nothing_happens(
        runs, lambda: runs.api.post(url, content=body, headers=headers)
    )
    assert response.status_code in (400, 422)
    assert (await runs.api.post(url, json={})).status_code == 201


# What is refused


async def test_only_a_run_that_failed_or_was_cancelled(runs: Runs, parts: Parts) -> None:
    run_id = await runs.submit(line(call("a")))
    for state in ("pending", "running", "succeeded"):
        if state == "running":
            await parts.orchestrator.start_next_run()
        if state == "succeeded":
            assert await play(runs, parts, run_id) == state
        response = await nothing_happens(runs, lambda: ask(runs, run_id))
        assert code(response) == (409, "run_not_recoverable")
        assert state in response.json()["error"]["message"]
        shown = await preview(runs, run_id)
        assert (shown["possible"], shown["obstacle"]) == (False, "run_not_recoverable")
        assert shown["reused_step_count"] is None
    for unknown in (str(uuid4()), "x"):
        expected = (404, "run_not_found") if unknown != "x" else (422, "unprocessable_content")
        assert code(await ask(runs, unknown)) == expected
        assert code(await runs.api.get(f"/runs/{unknown}/recovery")) == expected


def set_switch(runs: Runs, monkeypatch: pytest.MonkeyPatch, **settings: Any) -> None:
    app: Any = runs.api._transport.app  # type: ignore[attr-defined]
    changed = app.state.settings.model_copy(update=settings)
    monkeypatch.setattr(app.state, "settings", changed)


@pytest.mark.parametrize("obstacle", ["archived", "closed", "outdated", "unknown_type"])
async def test_an_obstacle(
    runs: Runs, parts: Parts, monkeypatch: pytest.MonkeyPatch, obstacle: str
) -> None:
    """Also for format 1. What was created before stays available, and an engine finishes it."""
    body = line(
        node("pass"), node("check", "condition", field="n", operator="greater_than", value=3)
    )
    first = await failed(runs, parts, body, {"n": "text"})
    other = await failed(runs, parts, body, {"n": "text"})
    second = await recover(runs, other)
    workflows = [(await runs.read(run_id))["workflow_id"] for run_id in (first, other)]
    match obstacle:
        case "archived":
            expected = "workflow_archived"
            for workflow_id in workflows:
                url = f"/workflows/{workflow_id}"
                headers = match((await runs.api.get(url)).json()["revision"])
                assert (await runs.api.post(f"{url}/archive", headers=headers)).is_success
        case "closed":
            expected = "retries_not_enabled"
            set_switch(runs, monkeypatch, api_retries_enabled=False)
        case "outdated":
            expected = "workers_outdated"
            await runs.rows(WORKER, able=True)
            assert (await preview(runs, first))["possible"] is True
            await runs.rows(WORKER, able=False)
        case "unknown_type":
            expected = "version_not_runnable"
            await hide_type(runs, first)
    response = await nothing_happens(runs, lambda: ask(runs, first))
    assert code(response) == (409, expected)
    shown = await preview(runs, first)
    assert (shown["possible"], shown["obstacle"]) == (False, expected)
    assert shown["reused_step_count"] == (None if obstacle == "unknown_type" else 2)
    failure = (await runs.api.get(f"/failures/{first}")).json()["recovery"]
    assert failure == {name: shown[name] for name in failure}
    # The answer to a repeated request never depends on what has changed since.
    again = await ask(runs, other, "whatever")
    assert (again.status_code, again.json()["id"]) == (200, second)
    assert await play(runs, parts, second) == "failed"


@pytest.mark.parametrize("damage", ["output", "step", "attempt"])
async def test_a_run_whose_data_is_damaged(
    runs: Runs, parts: Parts, caplog: pytest.LogCaptureFixture, damage: str
) -> None:
    """A missing result is never replaced by something else."""
    first = await failed(runs, parts, line(call("a"), call("b", BAD)))
    match damage:
        case "output":
            await runs.rows("DELETE FROM step_outputs WHERE node_id = 'a'")
        case "step":
            await runs.rows("DELETE FROM step_outputs WHERE node_id = 'a'")
            await runs.rows("DELETE FROM step_attempts WHERE node_id = 'a'")
            await runs.rows("DELETE FROM run_events WHERE node_id = 'a'")
            await runs.rows("DELETE FROM steps WHERE node_id = 'a'")
        case "attempt":
            # Without it, nobody knows why the step has failed, so its effect is in doubt.
            await runs.rows("DELETE FROM step_attempts WHERE node_id = 'b'")
            response = await nothing_happens(runs, lambda: ask(runs, first))
            assert code(response) == (409, "confirmation_required")
            return
    response = await nothing_happens(runs, lambda: ask(runs, first))
    assert code(response) == (409, "run_not_recoverable")
    assert "incomplete" in response.json()["error"]["message"]
    shown = await preview(runs, first)
    assert (shown["possible"], shown["obstacle"]) == (False, "run_not_recoverable")
    assert "can't be continued" in caplog.text


async def test_a_result_of_a_run_further_back_is_missing(runs: Runs, parts: Parts) -> None:
    first = await failed(runs, parts, line(call("a"), call("b", BAD, BAD)))
    second = await recover(runs, first)
    assert await play(runs, parts, second) == "failed"
    await runs.rows("DELETE FROM step_outputs WHERE node_id = 'a'")
    assert code(await ask(runs, second)) == (409, "run_not_recoverable")


async def test_a_lost_result_before_a_step_that_was_cancelled(runs: Runs, parts: Parts) -> None:
    """The state alone looks possible. The step would be skipped, and the run would succeed."""
    first = await interrupted(runs, parts, "call", expired=False)
    await runs.rows("DELETE FROM step_outputs WHERE node_id = 'start'")
    assert code(await nothing_happens(runs, lambda: ask(runs, first))) == (
        409,
        "run_not_recoverable",
    )


# Failures


async def test_failures_show_what_is_possible_and_what_was_done(runs: Runs, parts: Parts) -> None:
    body = workflow(
        call("a"),
        call("pay", BUSY, BUSY, kind="charge"),
        node("check", "condition", field="x", operator="exists"),
        call("never"), edges=["start a", "a pay", "start check", "check:true never"],
    )  # fmt: skip
    first = await runs.submit(body)
    assert await play(runs, parts, first) == "failed"
    other = await failed(runs, parts, line(call("x", BAD)))

    async def ids(**query: Any) -> list[str]:
        return [f["run_id"] for f in await pages(runs.api, "/failures", **query)]

    found = (await runs.api.get(f"/failures/{first}")).json()
    assert found["recovery"] == {
        "possible": True,
        "obstacle": None,
        "reused_step_count": 3,
        "skipped_step_count": 1,
        "repeated_step_count": 1,
        "needs_confirmation": ["pay"],
    }
    assert (found["recovers_run_id"], found["recovered_by_run_id"]) == (None, None)
    shown = await preview(runs, first)
    assert {name: shown[name] for name in found["recovery"]} == found["recovery"]
    assert [step["node_id"] for step in shown["repeated_steps"]] == ["pay"]
    assert [step["node_id"] for step in shown["skipped_steps"]] == ["never"]
    assert {step["node_id"] for step in shown["reused_steps"]} == {"start", "a", "check"}
    assert await ids(recovered="true") == []
    second = await recover(runs, first, "pay")
    assert await ids(recovered="true") == [first]
    assert await ids(recovered="false") == [other]
    assert await play(runs, parts, second) == "failed"
    assert await ids() == [second, other, first]
    assert await ids(recovered="false", limit=1) == [second, other]
    assert await ids(recovered="false", reason="permanent") == [other]
    found = (await runs.api.get(f"/failures/{first}")).json()
    assert (found["recovered_by_run_id"], found["recovery"]["possible"]) == (second, False)
    assert found["recovery"]["obstacle"] is None
    listed = {f["run_id"]: f for f in await pages(runs.api, "/failures")}
    assert listed[second]["recovers_run_id"] == first
    triggers = [(await runs.read(run_id))["trigger"] for run_id in (first, second)]
    assert triggers == ["manual", "recovery"]
    assert listed[first]["recovered_by_run_id"] == second


# Several at the same time


@pytest.mark.parametrize("number", [2, 10, 100])
async def test_many_requests_create_one_run(runs: Runs, parts: Parts, number: int) -> None:
    first = await failed(runs, parts, line(call("a"), call("b", BAD)))
    answers = await asyncio.gather(*(ask(runs, first) for _ in range(number)))
    assert Counter(answer.status_code for answer in answers) == {201: 1, 200: number - 1}
    (second,) = {answer.json()["id"] for answer in answers}
    linked = "SELECT id::text FROM runs WHERE recovers_run_id = :id"
    assert await runs.rows(linked, id=UUID(first)) == [(second,)]
    assert len(await runs.rows("SELECT 1 FROM steps WHERE run_id = :id", id=UUID(second))) == 3
    assert await play(runs, parts, second) == "succeeded"


async def test_one_request_waits_for_another_one(runs: Runs, parts: Parts) -> None:
    """The second one comes while the first one has saved everything, but not committed it."""
    first = await failed(runs, parts, line(call("a"), call("b", BAD)))
    copy = """
        INSERT INTO runs (id, workflow_id, workflow_version, state, input, recovers_run_id,
            origin_run_id)
        SELECT gen_random_uuid(), workflow_id, workflow_version, 'pending', input, id, id
        FROM runs WHERE id = :id
    """
    for commits in (False, True):
        async with runs.database.connect() as other:
            await other.execute(text(copy), {"id": UUID(first)})
            asking = await queued(runs, ask(runs, first))
            await (other.commit() if commits else other.rollback())
        if not commits:
            response = await asking
            assert response.status_code == 201
            await runs.rows("DELETE FROM runs WHERE recovers_run_id IS NOT NULL")
    assert (await asking).status_code == 200


async def test_a_workflow_that_is_being_archived(runs: Runs, parts: Parts) -> None:
    first = await failed(runs, parts, line(call("a", BAD)))
    workflow_id = UUID((await runs.read(first))["workflow_id"])
    archive = text("UPDATE workflows SET archived_at = now() WHERE id = :id")
    async with runs.database.begin() as other:
        await other.execute(archive, {"id": workflow_id})
        asking = await queued(runs, ask(runs, first))
    assert code(await asking) == (409, "workflow_archived")
    assert (await runs.read(first))["recovered_by_run_id"] is None


async def test_directly_after_the_failure(runs: Runs, parts: Parts) -> None:
    """Somebody asks again and again while the run is about to fail."""
    first = await runs.submit(line(call("a"), call("b", BAD, seconds=0.2)))
    playing = asyncio.create_task(play(runs, parts, first))
    seen = Counter[int]()
    while (response := await ask(runs, first)).status_code != 201:
        assert code(response) == (409, "run_not_recoverable")
        seen[response.status_code] += 1
    assert await playing == "failed"
    assert seen[409] > 0
    assert await play(runs, parts, response.json()["id"]) == "succeeded"


async def test_continuing_and_cancelling_at_the_same_time(runs: Runs, parts: Parts) -> None:
    """Either the run is cancelled first, and then continued, or the request is refused."""
    for _ in range(10):
        first = await runs.submit(line(call("a"), call("b")))
        await parts.orchestrator.start_next_run()
        cancelling = runs.api.post(f"/runs/{first}/cancel")
        response, cancelled = await asyncio.gather(ask(runs, first), cancelling)
        assert cancelled.json()["state"] == "cancelled"
        if response.status_code != 201:
            assert code(response) == (409, "run_not_recoverable")
            response = await ask(runs, first)
        second = response.json()["id"]
        # And the other way round: the new run is cancelled while it is being started.
        await asyncio.gather(
            runs.api.post(f"/runs/{second}/cancel"), parts.orchestrator.start_next_run()
        )
        assert await runs.finish(second) == "cancelled"


async def test_two_orchestrators(
    runs: Runs, parts: Parts, engine_settings: EngineSettings, outside: Outside
) -> None:
    other = Parts(runs.database, engine_settings, {**BUILTIN_HANDLERS, **outside.handlers()})
    second = [
        await recover(runs, await failed(runs, parts, line(call("a"), call("b", BAD))))
        for _ in range(5)
    ]
    done = await asyncio.gather(
        *(play(runs, each, run_id) for run_id in second for each in (parts, other))
    )
    assert set(done) == {"succeeded"}
    assert set(outside.starts.values()) == {1, 2}


# Losing the database


async def test_a_failure_while_creating_leaves_no_trace(
    runs: Runs, parts: Parts, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = await failed(runs, parts, line(call("a"), call("b", BAD)))

    def fail(*_: object) -> None:
        raise RuntimeError("after the run and its steps were inserted")

    with monkeypatch.context() as patch:
        patch.setattr(storage, "_new_event", fail)
        response = await nothing_happens(runs, lambda: ask(runs, first))
        assert response.status_code == 500
    assert await play(runs, parts, await recover(runs, first)) == "succeeded"


@pytest.mark.parametrize("committed", [False, True])
async def test_the_connection_is_lost(
    runs: Runs,
    parts: Parts,
    gated_settings: EngineSettings,
    postgres_gate: Gate,
    *,
    committed: bool,
) -> None:
    """Before the commit, nothing was saved. After it, only the answer is missing.

    The caller can't tell the two apart, and simply asks again.
    """
    first = await failed(runs, parts, line(call("a"), call("b", BAD)))
    gated = create_engine(gated_settings)
    break_it = postgres_gate.mute if committed else postgres_gate.close
    # SQLAlchemy says this directly before it sends the commit.
    event.listen(gated.sync_engine, "commit", lambda _: break_it())
    app: Any = runs.api._transport.app  # type: ignore[attr-defined]
    engine, app.state.engine = app.state.engine, gated
    before = await runs.rows(COUNTS)
    try:
        response = await ask(runs, first)
    finally:
        app.state.engine = engine
        postgres_gate.open()
        await gated.dispose()
    assert code(response) == (503, "database_unavailable")
    # PostgreSQL has received the commit if only the answers were lost.
    assert (await runs.rows(COUNTS) == before) is not committed
    answer = await ask(runs, first)
    assert answer.status_code == (200 if committed else 201), answer.text
    links = await runs.rows("SELECT count(*) FROM runs WHERE recovers_run_id IS NOT NULL")
    assert links == [(1,)]
    assert await play(runs, parts, answer.json()["id"]) == "succeeded"


# What PostgreSQL itself makes sure of


async def refused(runs: Runs, statement: str, reason: str, **values: Any) -> None:
    with pytest.raises(DBAPIError) as caught:
        await runs.rows(statement, **values)
    assert reason in str(caught.value.orig)


async def test_the_database_allows_only_a_chain(runs: Runs, parts: Parts) -> None:
    first = await failed(runs, parts, line(call("a"), call("b", BAD, BAD)))
    second = await recover(runs, first)
    assert await play(runs, parts, second) == "failed"
    stranger = await failed(runs, parts, line(call("a"), call("b", BAD)))
    waiting = await runs.submit(line(call("a")))
    insert = """
        INSERT INTO runs (id, workflow_id, workflow_version, state, input, recovers_run_id,
            origin_run_id)
        SELECT gen_random_uuid(), workflow_id, workflow_version, 'pending', input, :ended, :origin
        FROM runs WHERE id = :like
    """
    a, b, c, d = (UUID(run_id) for run_id in (first, second, stranger, waiting))
    await refused(runs, insert, '"uq_runs_recovers_run_id"', ended=a, origin=a, like=a)
    links = '"recovery_links"'
    for ended, origin, like in ((b, b, b), (b, c, b), (c, c, a), (d, d, d), (uuid4(), a, a)):
        await refused(runs, insert, links, ended=ended, origin=origin, like=like)
    for change in ("recovers_run_id = NULL, origin_run_id = NULL", f"origin_run_id = '{c}'"):
        await refused(runs, f"UPDATE runs SET {change} WHERE id = :id", links, id=b)  # noqa: S608

    # Nothing disappears that another run needs. A whole chain can be deleted together.
    third = UUID(await recover(runs, second))
    for run_id in (a, b):
        await refused(runs, "DELETE FROM runs WHERE id = :id", "violates foreign key", id=run_id)
    await refused(
        runs, "DELETE FROM steps WHERE run_id = :id AND node_id = 'a'", "violates foreign key", id=a
    )
    await runs.rows("DELETE FROM runs WHERE :id IN (id, origin_run_id)", id=a)
    left = await runs.rows("SELECT id FROM runs WHERE id = ANY(:ids)", ids=[a, b, third])
    assert left == []


async def test_an_engine_that_does_not_know_recovery_runs(
    runs: Runs,
    parts: Parts,
    engine_settings: EngineSettings,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """It would skip everything after a reused step, and call that a success. So it can't start."""
    first = await failed(runs, parts, line(call("a"), call("b", BAD)))
    second = await recover(runs, first)
    plain = await runs.submit(line(node("x")))

    async def as_an_old_one(statement: str) -> None:
        async with runs.database.begin() as connection:
            await connection.execute(text("SET LOCAL flowforge.recovery = 'off'"))
            await connection.execute(text(statement), {"id": UUID(second)})

    for change in ("state = 'running'", "state = 'succeeded', finished_at = now()"):
        with pytest.raises(DBAPIError, match="can't execute recovery runs"):
            await as_an_old_one(f"UPDATE runs SET {change} WHERE id = :id")  # noqa: S608
    assert (await runs.read(second))["state"] == "pending"
    # Its orchestrator sets the run aside, and goes on with the others.
    with monkeypatch.context() as patch:
        # As before migration 0007. Everything else is the engine as it is.
        patch.setattr(
            "flowforge_engine.main.create_engine",
            lambda settings, *_: create_async_engine(settings.database_url),
        )
        async with running(engine_settings):
            assert await runs.finish(plain) == "succeeded"
    assert "This run can't be continued" in caplog.text
    assert (await runs.read(second))["state"] == "pending"
    assert await parts.orchestrator.start_next_run()
    # It can't claim a step either, but may cancel a run and wake its steps.
    with pytest.raises(DBAPIError, match="can't execute recovery runs"):
        await as_an_old_one("UPDATE runs SET claimed_at = now() WHERE id = :id")
    await as_an_old_one("UPDATE runs SET parked = true WHERE id = :id")
    await as_an_old_one("UPDATE runs SET parked = false WHERE id = :id")
    await as_an_old_one("UPDATE runs SET state = 'cancelled', finished_at = now() WHERE id = :id")


async def test_a_plan_of_another_workflow(runs: Runs, parts: Parts) -> None:
    """Whoever calls the function can't combine a run with the wrong definition."""
    first, other = [
        await failed(runs, parts, line(call("a"), call(name, BAD))) for name in ("b", "c")
    ]
    losses = Losses(runs, 60)
    async with AsyncSession(runs.database) as session, session.begin():
        ended = await load_ended_run(session, await losses.plan(UUID(first)), UUID(first))
        with pytest.raises(RecoveryError, match="another workflow"):
            await storage.create_recovery_run(session, await losses.plan(UUID(other)), ended, ())
    assert (await runs.read(first))["recovered_by_run_id"] is None
