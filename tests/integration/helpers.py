"""Short ways to use the API in tests."""

from typing import Any
from uuid import uuid4

from httpx import AsyncClient

START = {"id": "start", "type": "core.manual_start", "type_version": 1, "name": "Start"}


def constant(value: object, node: str = "value") -> dict[str, Any]:
    kind = {"type": "core.constant", "type_version": 1, "settings": {"value": value}}
    return {"id": node, "name": node, **kind}


def edge(source: str, target: str, port: str = "main") -> dict[str, str]:
    return {"id": f"{source}-{target}", "source": source, "source_port": port, "target": target}


def content(value: object = 1) -> dict[str, Any]:
    return {
        "name": "Example",
        "nodes": [START, constant(value)],
        "edges": [edge("start", "value")],
    }


async def create(api: AsyncClient, body: dict[str, Any] | None = None) -> dict[str, Any]:
    response = await api.post("/workflows", json=body or content())
    assert response.status_code == 201, response.text
    return dict(response.json())


async def publish(api: AsyncClient, workflow: dict[str, Any]) -> dict[str, Any]:
    response = await api.post(
        f"/workflows/{workflow['id']}/publish", headers=match(workflow["revision"])
    )
    assert response.status_code == 201, response.text
    return dict(response.json())


async def published(api: AsyncClient, body: dict[str, Any] | None = None) -> str:
    workflow = await create(api, body)
    await publish(api, workflow)
    return str(workflow["id"])


async def start(api: AsyncClient, workflow_id: str, **body: Any) -> dict[str, Any]:
    response = await api.post(f"/workflows/{workflow_id}/runs", json=body, headers=key())
    assert response.status_code == 201, response.text
    return dict(response.json())


async def pages(api: AsyncClient, path: str, **query: Any) -> list[dict[str, Any]]:
    """Read every page of a list."""
    items: list[dict[str, Any]] = []
    while True:
        response = await api.get(path, params=query)
        assert response.status_code == 200, response.text
        page = response.json()
        assert len(page["items"]) <= query.get("limit", 50)
        assert not any(item in items for item in page["items"]), "an item is on two pages"
        items += page["items"]
        if page["next_cursor"] is None:
            return items
        query["cursor"] = page["next_cursor"]


def match(revision: int) -> dict[str, str]:
    return {"If-Match": f'"{revision}"'}


def key(value: str | None = None) -> dict[str, str]:
    return {"Idempotency-Key": value or str(uuid4())}
