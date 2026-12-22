import asyncio
import json
from collections import Counter
from typing import Any
from uuid import UUID, uuid4

import pytest
from conftest import ROOT, Stack
from helpers import constant, content, create, edge, key, match, pages, publish, published, start
from httpx import AsyncClient, Response
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from flowforge_api import workflows
from flowforge_core.builtin import BUILTIN_TYPES
from flowforge_core.definition import WorkflowDefinition
from flowforge_core.json_values import parse_strictly
from flowforge_core.planning import plan_execution
from flowforge_core.serialization import canonical_json, to_json


def code(response: Response) -> tuple[int, str]:
    return response.status_code, response.json()["error"]["code"]


async def test_a_new_workflow_can_be_read_again(api: AsyncClient) -> None:
    response = await api.post("/workflows", json={"name": "Empty draft"})
    created = response.json()
    url = f"/api/v1/workflows/{created['id']}"
    assert (response.status_code, response.headers["location"]) == (201, url)
    assert (created["revision"], response.headers["etag"]) == (1, '"1"')
    assert created["latest_version"] is None
    assert created["draft"] == {
        "schema_version": 1,
        "id": created["id"],
        "version": 1,
        "name": "Empty draft",
        "description": "",
        "nodes": [],
        "edges": [],
        "metadata": {},
    }
    again = await api.get(f"/workflows/{created['id']}")
    assert (again.json(), again.headers["etag"]) == (created, '"1"')


async def test_the_server_decides_about_id_and_version(api: AsyncClient) -> None:
    created = await create(api, content() | {"id": "imported", "version": 7})
    assert created["draft"]["id"] == created["id"] != "imported"
    assert created["draft"]["version"] == 1


async def test_an_update_replaces_only_the_given_fields(api: AsyncClient) -> None:
    workflow = await create(api)
    url = f"/workflows/{workflow['id']}"
    changed = await api.patch(url, json={"name": "New"}, headers=match(1))
    assert changed.json()["name"] == "New"
    assert changed.json()["draft"] == workflow["draft"] | {"name": "New"}
    assert (changed.json()["revision"], changed.headers["etag"]) == (2, '"2"')
    assert (await api.get(url)).json() == changed.json()


async def test_values_that_python_finds_equal_are_still_changes(api: AsyncClient) -> None:
    workflow = await create(api, content(value=1))
    url = f"/workflows/{workflow['id']}"
    for revision, value in enumerate([True, 1.0, 1], start=1):
        body = {"nodes": content(value)["nodes"]}
        response = await api.patch(url, json=body, headers=match(revision))
        assert response.json()["revision"] == revision + 1
        saved = (await api.get(url)).json()["draft"]["nodes"][1]["settings"]["value"]
        assert repr(saved) == repr(value)


async def test_an_update_without_a_difference_keeps_the_revision(api: AsyncClient) -> None:
    workflow = await create(api)
    url = f"/workflows/{workflow['id']}"
    for body in ({}, content(), workflow["draft"]):
        response = await api.patch(url, json=body, headers=match(1))
        assert response.json() == workflow


async def test_malformed_updates_change_nothing(api: AsyncClient) -> None:
    workflow = await create(api)
    url = f"/workflows/{workflow['id']}"
    for body in ({"typo": 1}, {"name": None}, {"nodes": [{"id": "a"}]}, {"schema_version": 2}):
        response = await api.patch(url, json=body, headers=match(1))
        assert code(response) == (422, "invalid_format")
        assert response.json()["error"]["issues"][0]["path"].startswith(f"/{next(iter(body))}")
    assert (await api.get(url)).json() == workflow


async def test_a_change_needs_the_current_revision(api: AsyncClient) -> None:
    workflow = await create(api)
    url = f"/workflows/{workflow['id']}"
    await api.patch(url, json={"name": "Second"}, headers=match(1))
    for method, path in (("PATCH", url), ("POST", f"{url}/publish"), ("POST", f"{url}/archive")):
        response = await api.request(method, path, json={"name": "Lost"})
        assert code(response) == (428, "revision_required")
        for outdated in ('"1"', '"3"', "2", "*", 'W/"2"'):
            headers = {"If-Match": outdated}
            response = await api.request(method, path, json={"name": "Lost"}, headers=headers)
            assert code(response) == (412, "revision_outdated")
    assert (await api.get(url)).json()["name"] == "Second"


async def test_simultaneous_updates_never_overwrite_each_other(api: AsyncClient) -> None:
    workflow = await create(api)
    url = f"/workflows/{workflow['id']}"
    names = [f"Editor {number}" for number in range(10)]
    responses = await asyncio.gather(
        *(api.patch(url, json={"name": name}, headers=match(1)) for name in names)
    )
    assert Counter(response.status_code for response in responses) == {200: 1, 412: 9}
    winner = next(r.json() for r in responses if r.status_code == 200)
    assert (await api.get(url)).json() == winner
    assert winner["revision"] == 2


async def test_validation_reports_problems_and_changes_nothing(api: AsyncClient) -> None:
    broken = content() | {"edges": [edge("start", "ghost")]}
    workflow = await create(api, broken)
    response = await api.post(f"/workflows/{workflow['id']}/validate")
    result = response.json()
    assert (response.status_code, result["is_valid"]) == (200, False)
    assert [(i["code"], i["path"], i["edges"]) for i in result["issues"]] == [
        ("unknown_target_node", "/edges/0/target", ["start-ghost"]),
        ("missing_input", "/nodes/1", []),
    ]
    valid = await create(api)
    response = await api.post(f"/workflows/{valid['id']}/validate")
    assert response.json() == {"is_valid": True, "issues": []}
    assert (await api.get(f"/workflows/{valid['id']}")).json() == valid


async def test_an_invalid_draft_cannot_be_published(api: AsyncClient) -> None:
    workflow = await create(api, {"name": "Empty"})
    url = f"/workflows/{workflow['id']}"
    response = await api.post(f"{url}/publish", headers=match(1))
    assert code(response) == (422, "invalid_workflow")
    assert [issue["code"] for issue in response.json()["error"]["issues"]] == ["empty_workflow"]
    assert await pages(api, f"{url}/versions") == []
    assert (await api.get(url)).json() == workflow


async def test_editing_after_publication_leaves_the_version_alone(api: AsyncClient) -> None:
    workflow = await create(api, content("first"))
    url = f"/workflows/{workflow['id']}"
    response = await api.post(f"{url}/publish", headers=match(1))
    first = response.json()
    assert response.headers["location"] == f"/api/v1{url}/versions/1"
    assert (first["version"], first["revision"], response.headers["etag"]) == (1, 2, '"2"')
    assert first["definition"] == workflow["draft"]

    draft = (await api.get(url)).json()
    assert draft["latest_version"] == 1
    assert draft["draft"] == workflow["draft"] | {"version": 2}
    body = {"nodes": content("second")["nodes"]}
    changed = (await api.patch(url, json=body, headers=match(2))).json()
    second = await publish(api, changed)
    assert second["version"] == 2

    expected = {
        name: first[name] for name in ("workflow_id", "version", "published_at", "definition")
    }
    assert (await api.get(f"{url}/versions/1")).json() == expected
    assert (await api.get(f"{url}/versions/2")).json()["definition"] == changed["draft"]
    assert [v["version"] for v in await pages(api, f"{url}/versions", limit=1)] == [2, 1]
    listed = {item["id"]: item for item in await pages(api, "/workflows")}
    assert listed[workflow["id"]]["latest_version"] == 2


async def test_simultaneous_publications_create_one_version(api: AsyncClient) -> None:
    workflow = await create(api)
    url = f"/workflows/{workflow['id']}"
    responses = await asyncio.gather(
        *(api.post(f"{url}/publish", headers=match(1)) for _ in range(10))
    )
    assert Counter(response.status_code for response in responses) == {201: 1, 412: 9}
    assert [v["version"] for v in await pages(api, f"{url}/versions")] == [1]


async def test_competing_publishers_get_numbers_without_gaps(api: AsyncClient) -> None:
    url = f"/workflows/{(await create(api))['id']}"

    async def insist() -> int:
        while True:
            tag = (await api.get(url)).headers["etag"]
            response = await api.post(f"{url}/publish", headers={"If-Match": tag})
            if response.status_code == 201:
                return int(response.json()["version"])
            assert response.status_code == 412

    numbers = await asyncio.gather(*(insist() for _ in range(5)))
    assert sorted(numbers) == [1, 2, 3, 4, 5]


async def test_publishing_and_editing_at_once_cannot_mix(api: AsyncClient) -> None:
    for _ in range(5):
        workflow = await create(api, content("old"))
        url = f"/workflows/{workflow['id']}"
        body = {"nodes": content("new")["nodes"]}
        published_, edited = await asyncio.gather(
            api.post(f"{url}/publish", headers=match(1)),
            api.patch(url, json=body, headers=match(1)),
        )
        assert sorted([published_.status_code // 100, edited.status_code // 100]) == [2, 4]
        if published_.status_code == 201:
            assert published_.json()["definition"] == workflow["draft"]


@pytest.mark.parametrize(
    "change",
    [
        "UPDATE workflow_versions SET definition = definition",
        "DELETE FROM workflow_versions",
        "TRUNCATE workflow_versions CASCADE",
    ],
)
async def test_the_database_refuses_to_change_versions(
    api: AsyncClient, engine: AsyncEngine, change: str
) -> None:
    await published(api)
    async with engine.connect() as connection:
        with pytest.raises(IntegrityError, match="published versions never change"):
            await connection.execute(text(change))


async def test_a_failure_while_publishing_leaves_no_trace(
    api: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    workflow = await create(api)
    url = f"/workflows/{workflow['id']}"

    async def fail(*_: object, **__: object) -> None:
        raise RuntimeError("after the version was inserted")

    with monkeypatch.context() as patch:
        patch.setattr(workflows, "_save", fail)
        assert (await api.post(f"{url}/publish", headers=match(1))).status_code == 500
    assert await pages(api, f"{url}/versions") == []
    assert (await api.get(url)).json() == workflow
    assert (await publish(api, workflow))["version"] == 1


async def test_archiving_ends_changes_and_keeps_history(api: AsyncClient) -> None:
    workflow_id = await published(api)
    url = f"/workflows/{workflow_id}"
    submitted = key()
    run = (await api.post(f"{url}/runs", json={}, headers=submitted)).json()
    archived = (await api.post(f"{url}/archive", headers=match(2))).json()
    assert archived["archived_at"]
    assert archived["revision"] == 3

    for response in (
        await api.patch(url, json={"name": "x"}, headers=match(3)),
        await api.post(f"{url}/publish", headers=match(3)),
        await api.post(f"{url}/archive", headers=match(3)),
        await api.post(f"{url}/runs", json={}, headers=key()),
    ):
        assert code(response) == (409, "workflow_archived")

    assert (await api.get(url)).json() == archived
    assert (await api.get(f"{url}/versions/1")).status_code == 200
    assert (await api.get(f"/runs/{run['id']}")).json() == run
    repeated = await api.post(f"{url}/runs", json={}, headers=submitted)
    assert (repeated.status_code, repeated.json()) == (200, run)
    assert workflow_id not in {item["id"] for item in await pages(api, "/workflows")}
    everything = await pages(api, "/workflows", include_archived=True)
    assert workflow_id in {item["id"] for item in everything}


async def test_pages_are_complete_and_ordered_while_workflows_are_added(api: AsyncClient) -> None:
    mine = [(await create(api, {"name": f"Page {number}"}))["id"] for number in range(5)]
    first = (await api.get("/workflows", params={"limit": 2})).json()
    assert [item["id"] for item in first["items"]] == mine[:2:-1]
    await create(api, {"name": "Newer"})
    rest = await pages(api, "/workflows", limit=2, cursor=first["next_cursor"])
    listed = [item["id"] for item in first["items"] + rest]
    assert listed[:5] == mine[::-1]
    assert len(listed) == len(set(listed))
    assert first["items"][0].keys() == {
        "id", "name", "revision", "latest_version", "created_at", "updated_at", "archived_at",
    }  # fmt: skip


async def test_missing_things(api: AsyncClient) -> None:
    nowhere, here = f"/workflows/{uuid4()}", f"/workflows/{await published(api)}"
    for response in (
        await api.get(nowhere),
        await api.patch(nowhere, json={}, headers=match(1)),
        await api.post(f"{nowhere}/validate"),
        await api.post(f"{nowhere}/publish", headers=match(1)),
        await api.post(f"{nowhere}/archive", headers=match(1)),
        await api.get(f"{nowhere}/versions"),
        await api.post(f"{nowhere}/runs", json={}, headers=key()),
    ):
        assert code(response) == (404, "workflow_not_found")
    assert code(await api.get(f"{here}/versions/2")) == (404, "version_not_found")


@pytest.mark.parametrize("example", ["order-review", "parallel-reports"])
async def test_a_saved_workflow_means_the_same_to_the_core(
    api: AsyncClient, engine: AsyncEngine, example: str
) -> None:
    path = ROOT / "docs" / "architecture" / "examples" / f"{example}.json"
    original = json.loads(path.read_text(encoding="utf-8"))
    workflow_id = await published(api, original)
    saved = (await api.get(f"/workflows/{workflow_id}/versions/1")).json()["definition"]
    identity = {"id": workflow_id, "version": 1}
    expected = parse_strictly(WorkflowDefinition, original | identity)
    loaded = parse_strictly(WorkflowDefinition, saved)
    assert loaded == expected
    assert (
        plan_execution(loaded, BUILTIN_TYPES).order == plan_execution(expected, BUILTIN_TYPES).order
    )
    async with engine.connect() as connection:
        query = text("SELECT definition::text FROM workflow_versions WHERE workflow_id = :id")
        assert await connection.scalar(query, {"id": workflow_id}) == to_json(expected)


async def test_unusual_values_are_saved_exactly(api: AsyncClient) -> None:
    value: dict[str, Any] = {
        "numbers": [1e23, 1e-300, -0.0, 1.0, 10**40, 0.1],
        "text": 'Größe → 📦 \\ " \n \u2028',
        "": None,
        "nested": [[], {}, [True, False]],
    }
    workflow_id = await published(api, content(value))
    saved = (await api.get(f"/workflows/{workflow_id}/versions/1")).json()
    assert canonical_json(saved["definition"]["nodes"][1]["settings"]["value"]) == canonical_json(
        value
    )


async def test_the_largest_workflow_is_accepted(api: AsyncClient) -> None:
    names = [f"n{number}" for number in range(9_999)]
    ends = zip(["start", *names], names, strict=False)
    body = content() | {
        "nodes": [content()["nodes"][0], *(constant(name, name) for name in names)],
        "edges": [edge(source, target) for source, target in ends],
    }
    workflow_id = await published(api, body)
    run = await start(api, workflow_id)
    assert len(await pages(api, f"/runs/{run['id']}/steps", limit=100)) == 10_000


async def test_a_lock_that_is_held_too_long_gives_up(
    api: AsyncClient, engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    workflow = await create(api)
    app: Any = api._transport.app  # type: ignore[attr-defined]
    quick = app.state.settings.model_copy(update={"database_timeout_seconds": 0.3})
    monkeypatch.setattr(app.state, "settings", quick)
    url = f"/workflows/{workflow['id']}"
    async with engine.begin() as other:
        query = text("SELECT 1 FROM workflows WHERE id = :id FOR UPDATE")
        await other.execute(query, {"id": workflow["id"]})
        response = await api.patch(url, json={"name": "x"}, headers=match(1))
        assert code(response) == (503, "database_unavailable")
    assert (await api.patch(url, json={"name": "x"}, headers=match(1))).status_code == 200


async def test_a_connection_lost_in_the_middle_is_reported_and_replaced(
    api: AsyncClient, engine: AsyncEngine
) -> None:
    workflow = await create(api)
    url = f"/workflows/{workflow['id']}"
    async with engine.begin() as other:
        query = text("SELECT 1 FROM workflows WHERE id = :id FOR UPDATE")
        await other.execute(query, {"id": workflow["id"]})
        waiting = asyncio.create_task(api.patch(url, json={"name": "x"}, headers=match(1)))
        await asyncio.sleep(0.5)
        end = text("SELECT count(pg_terminate_backend(pid)) FROM pg_locks WHERE NOT granted")
        assert await other.scalar(end) == 1
        assert code(await waiting) == (503, "database_unavailable")
    assert (await api.get(url)).json() == workflow


async def test_an_unexpected_database_error_reveals_nothing(
    api: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    existing = await create(api)
    monkeypatch.setattr(workflows, "uuid4", lambda: UUID(existing["id"]))
    response = await api.post("/workflows", json=content("hunter2"))
    assert code(response) == (500, "internal_server_error")
    assert "hunter2" not in response.text
    assert "workflows" not in response.text


def test_everything_survives_a_restart(stack: Stack) -> None:
    created = stack.send("POST", "/workflows", content())
    url = f"/workflows/{created.body['id']}"
    assert stack.send("POST", f"{url}/publish", If_Match='"1"').status == 201
    run = stack.send("POST", f"{url}/runs", {"input": {"x": 1}}, Idempotency_Key="once")
    assert run.status == 201
    paths = [url, f"{url}/versions/1", f"/runs/{run.body['id']}", f"/runs/{run.body['id']}/steps"]
    before = [stack.get(path) for path in paths]
    stack.compose("restart", "postgres", "api")
    stack.compose("up", "--wait", "--no-recreate", "--no-deps", "postgres", "api")
    assert [stack.get(path) for path in paths] == before
    again = stack.send("POST", f"{url}/runs", {"input": {"x": 1}}, Idempotency_Key="once")
    assert (again.status, again.body) == (200, run.body)


def test_contents_are_not_logged(stack: Stack) -> None:
    created = stack.send("POST", "/workflows", content("hunter2"))
    url = f"/workflows/{created.body['id']}"
    stack.send("PATCH", url, {"typo": "hunter2"}, If_Match='"1"')
    stack.send("POST", f"{url}/publish", If_Match='"1"')
    stack.send("POST", f"{url}/runs", {"input": {"x": "hunter2"}}, Idempotency_Key="hunter2")
    logs = stack.compose("logs", "--no-log-prefix", "api", "postgres")
    assert created.body["id"] in logs
    assert "hunter2" not in logs
