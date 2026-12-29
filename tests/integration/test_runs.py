import asyncio
from collections import Counter
from typing import Any
from uuid import uuid4

import pytest
from helpers import content, create, key, pages, publish, published, start
from httpx import AsyncClient, Response
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from flowforge_shared import runs


def code(response: Response) -> tuple[int, str]:
    return response.status_code, response.json()["error"]["code"]


async def test_a_new_run_waits_with_all_of_its_steps(api: AsyncClient) -> None:
    workflow_id = await published(api)
    response = await api.post(
        f"/workflows/{workflow_id}/runs", json={"input": {"order": 7}}, headers=key()
    )
    run = response.json()
    assert (response.status_code, response.headers["location"]) == (
        201,
        f"/api/v1/runs/{run['id']}",
    )
    assert run == {
        "id": run["id"],
        "workflow_id": workflow_id,
        "workflow_name": "Example",
        "workflow_version": 1,
        "state": "pending",
        "step_counts": {"pending": 2},
        "input": {"order": 7},
        "created_at": run["created_at"],
        "started_at": None,
        "finished_at": None,
        "deadline_at": None,
        "error_code": None,
        "trigger": "manual",
        "recovers_run_id": None,
        "recovered_by_run_id": None,
        "origin_run_id": None,
        "emptied_at": None,
    }
    assert (await api.get(f"/runs/{run['id']}")).json() == run
    steps = await pages(api, f"/runs/{run['id']}/steps", limit=1)
    assert [(s["node_id"], s["state"], s["attempt"], s["last_attempt"]) for s in steps] == [
        ("start", "pending", 0, None),
        ("value", "pending", 0, None),
    ]
    (event,) = await pages(api, f"/runs/{run['id']}/events")
    assert (event["sequence"], event["type"], event["node_id"]) == (1, "run_created", None)


async def test_repeating_a_request_returns_the_same_run(api: AsyncClient) -> None:
    url = f"/workflows/{await published(api)}/runs"
    headers = key()
    first = await api.post(url, json={"input": {"x": 1}}, headers=headers)
    same: list[dict[str, Any]] = [{"input": {"x": 1}}, {"input": {"x": 1}, "version": 1}]
    for body in same:
        again = await api.post(url, json=body, headers=headers)
        assert (again.status_code, again.json()) == (200, first.json())
        assert again.headers["location"] == first.headers["location"]
    different: list[dict[str, Any]] = [
        {},
        {"input": {"x": True}},
        {"input": {"x": 1}, "version": 2},
    ]
    for body in different:
        response = await api.post(url, json=body, headers=headers)
        assert code(response) == (409, "idempotency_key_reused")


async def test_an_input_that_grows_when_it_is_stored_is_refused(api: AsyncClient) -> None:
    workflow_id = await published(api)
    # 1e15 is stored as 1000000000000000.0, so the first step would find more than it may read.
    for amount, status in ((50_000, 201), (60_000, 413)):
        body = '{"input": {"x": [' + ",".join(["1e15"] * amount) + "]}}"
        headers = key() | {"Content-Type": "application/json"}
        response = await api.post(f"/workflows/{workflow_id}/runs", content=body, headers=headers)
        assert response.status_code == status
    assert code(response) == (413, "content_too_large")
    assert len(await pages(api, "/runs", workflow_id=workflow_id)) == 1


async def test_simultaneous_submissions_create_one_run(api: AsyncClient) -> None:
    workflow_id = await published(api)
    headers = key()
    responses = await asyncio.gather(
        *(api.post(f"/workflows/{workflow_id}/runs", json={}, headers=headers) for _ in range(10))
    )
    assert Counter(response.status_code for response in responses) == {201: 1, 200: 9}
    assert len({response.json()["id"] for response in responses}) == 1
    (run,) = await pages(api, "/runs", workflow_id=workflow_id)
    assert len(await pages(api, f"/runs/{run['id']}/steps")) == 2
    assert len(await pages(api, f"/runs/{run['id']}/events")) == 1


async def test_a_key_belongs_to_one_workflow(api: AsyncClient) -> None:
    headers = key()
    for _ in range(2):
        url = f"/workflows/{await published(api)}/runs"
        assert (await api.post(url, json={}, headers=headers)).status_code == 201


async def test_a_run_keeps_its_version(api: AsyncClient) -> None:
    workflow_id = await published(api)
    headers = key()
    url = f"/workflows/{workflow_id}/runs"
    old = (await api.post(url, json={}, headers=headers)).json()
    await publish(api, (await api.get(f"/workflows/{workflow_id}")).json())
    assert (await start(api, workflow_id))["workflow_version"] == 2
    assert (await start(api, workflow_id, version=1))["workflow_version"] == 1
    assert (await api.get(f"/runs/{old['id']}")).json() == old
    # Repeating the first request must not start the newer version.
    assert (await api.post(url, json={}, headers=headers)).json() == old


async def test_only_published_versions_can_run(api: AsyncClient) -> None:
    workflow = await create(api)
    url = f"/workflows/{workflow['id']}/runs"
    response = await api.post(url, json={}, headers=key())
    assert code(response) == (409, "workflow_not_published")
    await publish(api, workflow)
    response = await api.post(url, json={"version": 2}, headers=key())
    assert code(response) == (404, "version_not_found")


async def test_a_run_waits_for_a_workflow_that_is_being_archived(
    api: AsyncClient, engine: AsyncEngine
) -> None:
    workflow_id = await published(api)
    async with engine.begin() as other:
        archive = text("UPDATE workflows SET archived_at = now() WHERE id = :id")
        await other.execute(archive, {"id": workflow_id})
        submitting = asyncio.create_task(
            api.post(f"/workflows/{workflow_id}/runs", json={}, headers=key())
        )
        done, _ = await asyncio.wait([submitting], timeout=0.5)
        assert not done
    assert code(await submitting) == (409, "workflow_archived")
    assert await pages(api, "/runs", workflow_id=workflow_id) == []


async def test_a_failure_while_creating_leaves_no_trace(
    api: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    workflow_id = await published(api)
    url, headers = f"/workflows/{workflow_id}/runs", key()

    def fail(*_: object) -> None:
        raise RuntimeError("after the run and its steps were inserted")

    with monkeypatch.context() as patch:
        patch.setattr(runs, "_new_event", fail)
        assert (await api.post(url, json={}, headers=headers)).status_code == 500
    assert await pages(api, "/runs", workflow_id=workflow_id) == []
    assert (await api.post(url, json={}, headers=headers)).status_code == 201


async def test_runs_can_be_filtered_and_paged(api: AsyncClient) -> None:
    workflow_id = await published(api)
    mine = [(await start(api, workflow_id))["id"] for _ in range(5)]
    listed = await pages(api, "/runs", workflow_id=workflow_id, limit=2)
    assert [run["id"] for run in listed] == mine[::-1]
    assert "input" not in listed[0]
    assert await pages(api, "/runs", workflow_id=workflow_id, state="running") == []
    assert len(await pages(api, "/runs", workflow_id=workflow_id, state="pending")) == 5
    assert await pages(api, "/runs", workflow_id=str(uuid4())) == []


async def test_missing_runs(api: AsyncClient) -> None:
    for path in ("", "/steps", "/events"):
        assert code(await api.get(f"/runs/{uuid4()}{path}")) == (404, "run_not_found")


async def test_a_version_that_this_release_cannot_run(
    api: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from flowforge_api import runs as endpoint  # noqa: PLC0415 - next to its only use
    from flowforge_core.contracts import NodeRegistry  # noqa: PLC0415

    workflow_id = await published(api, content())
    nothing: Any = NodeRegistry([])
    monkeypatch.setattr(endpoint, "BUILTIN_TYPES", nothing)
    response = await api.post(f"/workflows/{workflow_id}/runs", json={}, headers=key())
    assert code(response) == (409, "version_not_runnable")
