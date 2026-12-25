"""Workflows in format 2 behind their switch, and format 1 beside them: T-16, T-17, T-22."""

import asyncio
import json
from typing import Any
from uuid import UUID, uuid4

import pytest
from conftest import ROOT, Stack
from engines import Parts, Runs, node, play, workflow
from helpers import content, create, key, match, publish, published, start
from httpx import AsyncClient, Response
from nodes import Outside, call

from flowforge_core.definition import WorkflowDefinition, read_definition
from flowforge_core.json_values import parse_strictly
from flowforge_core.serialization import to_json
from flowforge_engine.config import EngineSettings
from flowforge_engine.handlers import BUILTIN_HANDLERS
from flowforge_engine.registry import Registration

POLICY: dict[str, Any] = {"max_retries": 3}
EXAMPLES = ROOT / "docs" / "architecture" / "examples"
FILLED_IN = {
    "max_retries": 3,
    "initial_delay_seconds": 5,
    "max_delay_seconds": 300,
    "multiplier": 2,
    "jitter": "full",
    "give_up_after_seconds": 3600,
    "on": ["dependency_unavailable", "rate_limited", "service_failed", "timeout"],
}
# As the release before this one reports itself: it says nothing about formats.
WORKER = """
    INSERT INTO workers (id, name, version, node_types, state, ended, capacity, busy, counts,
        started_at, heartbeat_at, expires_at)
    VALUES (gen_random_uuid(), 'old', '0', '{}', :state, :ended, 4, 0, '{}', now(), now(),
        now() + make_interval(secs => :left))
"""


def code(response: Response) -> tuple[int, str]:
    return response.status_code, response.json()["error"]["code"]


def format_2(**policy: Any) -> dict[str, Any]:
    return workflow(call("call", **(policy or POLICY)), edges=["start call"])


def set_switch(runs: Runs, monkeypatch: pytest.MonkeyPatch, *, is_open: bool) -> None:
    app: Any = runs.api._transport.app  # type: ignore[attr-defined]
    changed = app.state.settings.model_copy(update={"api_retries_enabled": is_open})
    monkeypatch.setattr(app.state, "settings", changed)


async def saved(runs: Runs) -> list[tuple[Any, ...]]:
    """Everything about workflows and runs, as text."""
    return await runs.rows(
        "SELECT id::text, draft::text || revision || updated_at FROM workflows "
        "UNION ALL SELECT workflow_id::text, version || definition::text FROM workflow_versions "
        "UNION ALL SELECT id::text, state FROM runs ORDER BY 1, 2"
    )


# T-22: the switch


async def test_the_switch_is_closed_by_default(stack: Stack, api: AsyncClient) -> None:
    """In this process, and in the container as Docker Compose starts it."""
    refused = await api.post("/workflows", json=format_2())
    assert code(refused) == (422, "invalid_format")
    (issue,) = refused.json()["error"]["issues"]
    assert issue["path"] == "/schema_version"
    environment = json.loads(stack.compose("config", "--format", "json"))
    assert environment["services"]["api"]["environment"]["API_RETRIES_ENABLED"] == "false"
    lines = (ROOT / ".env.example").read_text().splitlines()
    assert "API_RETRIES_ENABLED=false" in lines


@pytest.mark.usefixtures("retries_enabled")
async def test_a_closed_switch_refuses_format_2_and_saves_nothing(
    runs: Runs, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What was made while it was open stays, can be read, and isn't used any more."""
    old = await create(runs.api)
    draft = await create(runs.api, format_2())
    used = await create(runs.api, format_2())
    await publish(runs.api, used)
    submitted = key("the-same")
    run = await runs.api.post(f"/workflows/{used['id']}/runs", json={}, headers=submitted)
    assert run.status_code == 201
    set_switch(runs, monkeypatch, is_open=False)
    before = await saved(runs)
    url = f"/workflows/{draft['id']}"
    refused = [
        await runs.api.post("/workflows", json=format_2()),
        await runs.api.post("/workflows", json=content() | {"schema_version": 2}),
        await runs.api.patch(url, json={"name": "Changed"}, headers=match(1)),
        await runs.api.patch(
            f"/workflows/{old['id']}", json={"schema_version": 2}, headers=match(1)
        ),
    ]
    assert {code(response) for response in refused} == {(422, "invalid_format")}
    refused = [
        await runs.api.post(f"{url}/publish", headers=match(1)),
        await runs.api.post(f"/workflows/{used['id']}/runs", json={}, headers=key()),
        await runs.api.post(f"/workflows/{used['id']}/runs", json={"version": 1}, headers=key()),
    ]
    assert {code(response) for response in refused} == {(409, "retries_not_enabled")}
    assert await saved(runs) == before
    # Reading, checking, repeating a request and cancelling work as before.
    assert (await runs.api.get(url)).json()["draft"]["schema_version"] == 2
    assert (await runs.api.get(f"/workflows/{used['id']}/versions/1")).status_code == 200
    assert (await runs.api.post(f"{url}/validate")).json()["is_valid"] is True
    again = await runs.api.post(f"/workflows/{used['id']}/runs", json={}, headers=submitted)
    assert (again.status_code, again.json()["id"]) == (200, run.json()["id"])
    cancelled = await runs.api.post(f"/runs/{run.json()['id']}/cancel")
    assert cancelled.json()["state"] == "cancelled"
    # And format 1 as always.
    await start(runs.api, await published(runs.api))


@pytest.mark.usefixtures("retries_enabled")
async def test_a_run_goes_on_after_the_switch_was_closed(
    runs: Runs, engine_settings: EngineSettings, monkeypatch: pytest.MonkeyPatch, outside: Outside
) -> None:
    body = workflow(call("call", "service_failed", **POLICY), edges=["start call"])
    run_id = await runs.submit(body)
    set_switch(runs, monkeypatch, is_open=False)
    parts = Parts(runs.database, engine_settings, {**BUILTIN_HANDLERS, **outside.handlers()})
    assert await play(runs, parts, run_id) == "succeeded"
    assert outside.of(run_id, "call") == 2


@pytest.mark.usefixtures("retries_enabled")
async def test_an_old_worker_keeps_format_2_from_being_used(
    runs: Runs, engine_settings: EngineSettings
) -> None:
    draft = await create(runs.api, format_2())
    used = await published(runs.api, format_2())
    plain = await published(runs.api)
    await runs.rows(WORKER, state="healthy", ended=None, left=60)
    # A current one beside it changes nothing.
    parts = Parts(runs.database, engine_settings)
    await Registration(parts.storage, uuid4(), {}, lambda: 0, asyncio.Event()).report()
    before = await saved(runs)
    refused = [
        await runs.api.post(f"/workflows/{draft['id']}/publish", headers=match(1)),
        await runs.api.post(f"/workflows/{used}/runs", json={}, headers=key()),
    ]
    assert {code(response) for response in refused} == {(409, "workers_outdated")}
    assert refused[0].json()["error"]["message"].startswith("1 of the workers ")
    assert await saved(runs) == before
    await start(runs.api, plain)
    changed = await runs.api.patch(
        f"/workflows/{draft['id']}", json={"name": "Drafts aren't executed"}, headers=match(1)
    )
    assert changed.status_code == 200
    # It ended, or nobody has heard of it for too long.
    for state, ended, left in (("offline", "stopped", 60), ("healthy", None, -1)):
        await runs.rows("DELETE FROM workers WHERE name = 'old'")
        await runs.rows(WORKER, state=state, ended=ended, left=left)
        await start(runs.api, used)
    await parts.close()


# T-17: everything that is refused, and what is filled in


REFUSED: list[tuple[Any, str]] = [
    ({}, "/max_retries"),
    ({"max_retries": 0}, "/max_retries"),
    ({"max_retries": -1}, "/max_retries"),
    ({"max_retries": None}, "/max_retries"),
    ({"max_retries": 11}, "/max_retries"),
    ({"max_retries": "3"}, "/max_retries"),
    ({"max_retries": 2.5}, "/max_retries"),
    ({"max_retries": True}, "/max_retries"),
    ({**POLICY, "initial_delay_seconds": 0}, "/initial_delay_seconds"),
    ({**POLICY, "initial_delay_seconds": 60, "max_delay_seconds": 30}, "/max_delay_seconds"),
    (
        {**POLICY, "initial_delay_seconds": 60, "give_up_after_seconds": 30},
        "/give_up_after_seconds",
    ),
    ({**POLICY, "initial_delay_seconds": 600}, "/max_delay_seconds"),
    ({**POLICY, "give_up_after_seconds": 2592000}, "/give_up_after_seconds"),
    ({**POLICY, "multiplier": 0}, "/multiplier"),
    ({**POLICY, "multiplier": 11}, "/multiplier"),
    ({**POLICY, "jitter": "some"}, "/jitter"),
    ({**POLICY, "on": []}, "/on"),
    ({**POLICY, "on": ["timeout", "timeout"]}, "/on"),
    ({**POLICY, "attempts": 4}, "/attempts"),
    ({**POLICY, "repeatable": True}, "/repeatable"),
    (3, ""),
]


@pytest.mark.usefixtures("retries_enabled")
@pytest.mark.parametrize(("policy", "path"), REFUSED, ids=[json.dumps(p) for p, _ in REFUSED])
async def test_a_policy_that_is_refused(runs: Runs, policy: Any, path: str) -> None:
    body = workflow(call("call", max_retries=1), edges=["start call"])
    body["nodes"][1]["retry"] = policy
    response = await runs.api.post("/workflows", json=body)
    assert code(response) == (422, "invalid_format")
    paths = [issue["path"] for issue in response.json()["error"]["issues"]]
    assert paths == [f"/nodes/1/retry{path}"]
    assert await runs.rows("SELECT count(*) FROM workflows WHERE draft->>'name' = 'refused'") == [
        (0,)
    ]


@pytest.mark.usefixtures("retries_enabled")
@pytest.mark.parametrize("seconds", [0, -1, 2_592_001, "60", 1.5])
async def test_a_deadline_that_is_refused(runs: Runs, seconds: Any) -> None:
    body = workflow(edges=[], limits={"deadline_seconds": seconds})
    response = await runs.api.post("/workflows", json=body)
    assert code(response) == (422, "invalid_format")
    (issue,) = response.json()["error"]["issues"]
    assert issue["path"] == "/limits/deadline_seconds"


@pytest.mark.usefixtures("retries_enabled")
@pytest.mark.parametrize(
    ("on", "kind", "problem"),
    [
        (["a_later_code"], "call", ("error", "unknown_failure_code")),
        (["invalid_input_type"], "call", ("error", "failure_not_retryable")),
        (["node_failed"], "charge", ("warning", "retry_without_effect")),
    ],
)
async def test_a_policy_is_checked_before_publishing(
    runs: Runs, on: list[str], kind: str, problem: tuple[str, str]
) -> None:
    body = workflow(call("call", kind=kind, max_retries=1, on=on), edges=["start call"])
    draft = await create(runs.api, body)
    checked = (await runs.api.post(f"/workflows/{draft['id']}/validate")).json()
    found = [(issue["severity"], issue["code"]) for issue in checked["issues"]]
    assert problem in found
    assert checked["is_valid"] == (problem[0] == "warning")
    response = await runs.api.post(f"/workflows/{draft['id']}/publish", headers=match(1))
    assert response.status_code == (201 if problem[0] == "warning" else 422)


@pytest.mark.usefixtures("retries_enabled")
async def test_a_draft_becomes_format_2_and_stays_it(runs: Runs) -> None:
    created = await create(runs.api, workflow(node("a"), edges=["start a"]))
    assert created["draft"]["schema_version"] == 1
    url = f"/workflows/{created['id']}"
    with_policy = [*created["draft"]["nodes"][:1], created["draft"]["nodes"][1] | {"retry": POLICY}]
    refused = await runs.api.patch(url, json={"nodes": with_policy}, headers=match(1))
    assert code(refused) == (422, "invalid_format")  # Format 1 has no policies.
    changed = await runs.api.patch(
        url, json={"schema_version": 2, "nodes": with_policy}, headers=match(1)
    )
    draft = changed.json()["draft"]
    assert (changed.status_code, draft["schema_version"]) == (200, 2)
    assert (draft["nodes"][0]["retry"], draft["limits"]) == (None, {"deadline_seconds": None})
    assert draft["nodes"][1]["retry"] == FILLED_IN
    renamed = await runs.api.patch(url, json={"name": "Still 2"}, headers=match(2))
    assert renamed.json()["draft"]["schema_version"] == 2
    await publish(runs.api, renamed.json())
    version = (await runs.api.get(f"{url}/versions/1")).json()["definition"]
    assert (version["schema_version"], version["nodes"][1]["retry"]) == (2, FILLED_IN)
    revision = (await runs.api.get(url)).json()["revision"]
    back = await runs.api.patch(url, json={"schema_version": 1}, headers=match(revision))
    assert code(back) == (422, "invalid_format")


@pytest.mark.usefixtures("retries_enabled")
@pytest.mark.parametrize("example", ["nightly-totals", "order-review"])
async def test_the_examples_in_format_2_are_saved_as_they_are(runs: Runs, example: str) -> None:
    path = EXAMPLES / "format-2" / f"{example}.json"
    original = json.loads(path.read_text(encoding="utf-8"))
    created = await create(runs.api, original)
    expected = read_definition(original | {"id": created["id"], "version": 1})
    query = "SELECT draft::text FROM workflows WHERE id = :id"
    assert await runs.rows(query, id=UUID(created["id"])) == [(to_json(expected),)]


# T-16: format 1


@pytest.mark.parametrize("is_open", [False, True], ids=["closed", "open"])
@pytest.mark.parametrize("example", ["order-review", "parallel-reports"])
async def test_format_1_is_saved_byte_for_byte_as_before(
    runs: Runs, monkeypatch: pytest.MonkeyPatch, example: str, *, is_open: bool
) -> None:
    set_switch(runs, monkeypatch, is_open=is_open)
    path = EXAMPLES / f"{example}.json"
    original = json.loads(path.read_text(encoding="utf-8"))
    workflow_id = await published(runs.api, original)
    expected = parse_strictly(WorkflowDefinition, original | {"id": workflow_id, "version": 1})
    query = "SELECT definition::text FROM workflow_versions WHERE workflow_id = :id"
    ((text_of_version,),) = await runs.rows(query, id=UUID(workflow_id))
    assert text_of_version == to_json(expected)
    assert "retry" not in text_of_version
    assert "limits" not in text_of_version
    created = await start(runs.api, workflow_id)
    assert (created["deadline_at"], created["error_code"]) == (None, None)
