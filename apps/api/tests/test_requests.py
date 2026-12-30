"""Everything about requests that is decided before the database is needed."""

import logging
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from httpx import AsyncClient

from flowforge_api.requests import (
    LARGE_BYTES,
    MAX_LARGE_REQUESTS,
    Moment,
    Number,
    decode_cursor,
    encode_cursor,
)
from flowforge_api.workflows import MAX_WORKFLOW_BYTES

JSON = {"Content-Type": "application/json"}


@pytest.mark.parametrize(
    ("body", "content_type", "status", "code"),
    [
        (b"{", "application/json", 400, "invalid_json"),
        (b'{"name": "a", "name": "b"}', "application/json", 400, "invalid_json"),
        (b"\xff", "application/json", 400, "invalid_json"),
        (b"[]", "application/json", 422, "invalid_format"),
        (b"{}", "application/json", 422, "invalid_format"),
        (b'{"name": "a", "metadata": {"x": NaN}}', "application/json", 422, "invalid_format"),
        (b'{"name": "a", "metadata": {"x": "\\u0000"}}', "application/json", 422, "invalid_format"),
        (b'{"name": "a", "schema_version": 2}', "application/json", 422, "invalid_format"),
        (b'{"name": "a"}', "text/plain", 415, "unsupported_media_type"),
        (b" " * (MAX_WORKFLOW_BYTES + 1), "application/json", 413, "content_too_large"),
    ],
    ids=lambda value: value[:40] if isinstance(value, bytes) else None,
)
async def test_bad_bodies_are_refused(
    client: AsyncClient, body: bytes, content_type: str, status: int, code: str
) -> None:
    headers = {"Content-Type": content_type}
    response = await client.post("/api/v1/workflows", content=body, headers=headers)
    assert (response.status_code, response.json()["error"]["code"]) == (status, code)


RETRY = {"max_retries": 3}
START = {"id": "a", "type": "core.manual_start", "type_version": 1, "name": "A"}


@pytest.mark.parametrize(
    ("body", "code", "path"),
    [
        ({"schema_version": 2}, "unsupported_schema_version", "/schema_version"),
        (
            {"schema_version": 2, "nodes": [START | {"retry": RETRY}]},
            "unsupported_schema_version",
            "/schema_version",
        ),
        ({"nodes": [START | {"retry": RETRY}]}, "invalid_format", "/nodes/0/retry"),
        ({"limits": {"deadline_seconds": 60}}, "invalid_format", "/limits"),
    ],
)
async def test_retries_and_deadlines_are_refused_until_they_are_enabled(
    client: AsyncClient, body: dict[str, Any], code: str, path: str
) -> None:
    """The core can read them since milestone 2C.1, but nothing could execute them."""
    response = await client.post("/api/v1/workflows", json={"name": "a", **body})
    assert response.status_code == 422
    (issue,) = response.json()["error"]["issues"]
    assert (issue["code"], issue["path"]) == (code, path)


async def test_format_errors_say_where_without_repeating_values(
    client: AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    node = {"id": "a", "type": "core.constant", "type_version": "hunter2", "name": "A"}
    body = {"name": "x", "nodes": [node], "typo": "hunter2"}
    response = await client.post("/api/v1/workflows", json=body)
    issues = response.json()["error"]["issues"]
    assert [(i["code"], i["path"], i["nodes"]) for i in issues] == [
        ("invalid_format", "/nodes/0/type_version", ["a"]),
        ("invalid_format", "/typo", []),
    ]
    assert "hunter2" not in response.text
    assert "hunter2" not in caplog.text


async def test_run_bodies_are_checked_strictly(client: AsyncClient) -> None:
    url, headers = f"/api/v1/workflows/{uuid4()}/runs", {"Idempotency-Key": "k"}
    bodies: list[dict[str, object]] = [{"version": "1"}, {"version": 0}, {"input": []}, {"typo": 1}]
    for body in bodies:
        response = await client.post(url, json=body, headers=headers)
        assert response.status_code == 422, body
        (field,) = response.json()["error"]["fields"]
        assert field.startswith(f"body.{next(iter(body))}: ")


@pytest.mark.parametrize("key", [None, "", "with space", "x" * 201])
async def test_a_run_needs_a_usable_idempotency_key(client: AsyncClient, key: str | None) -> None:
    headers = {} if key is None else {"Idempotency-Key": key}
    response = await client.post(f"/api/v1/workflows/{uuid4()}/runs", json={}, headers=headers)
    assert response.status_code == 422


@pytest.mark.parametrize(
    "path",
    [
        "/workflows/not-a-uuid",
        "/workflows?limit=0",
        "/workflows?limit=101",
        "/workflows?cursor=nonsense",
        f"/workflows/{uuid4()}/versions/0",
        "/runs?state=unknown",
        "/runs?workflow_id=1",
        f"/runs/{uuid4()}/steps?cursor=%F0%9F%93%A6",
    ],
)
async def test_bad_parameters_are_refused(client: AsyncClient, path: str) -> None:
    response = await client.get(f"/api/v1{path}")
    assert (response.status_code, response.json()["error"]["code"]) == (
        422,
        "unprocessable_content",
    )


@pytest.mark.parametrize(
    ("path", "position"),
    [
        ("/workflows", ("0001-01-01T00:00:00+23:00", UUID(int=1))),
        ("/runs", ("9999-12-31T23:59:59-23:00", UUID(int=1))),
        ("/runs", ("2026-01-01T00:00:00", UUID(int=1))),
        (f"/workflows/{UUID(int=1)}/versions", (2**31,)),
        (f"/runs/{UUID(int=1)}/events", (10**30,)),
        (f"/runs/{UUID(int=1)}/steps", ("\0",)),
    ],
)
async def test_invented_cursors_never_reach_the_database(
    client: AsyncClient, path: str, position: tuple[object, ...]
) -> None:
    response = await client.get(f"/api/v1{path}", params={"cursor": encode_cursor(*position)})
    assert response.status_code == 422


async def test_a_missing_database_is_reported_as_unavailable(client: AsyncClient) -> None:
    for response in (
        await client.get("/api/v1/workflows"),
        await client.post("/api/v1/workflows", json={"name": "x"}),
        await client.get(f"/api/v1/runs/{uuid4()}"),
    ):
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "database_unavailable"


async def test_browsers_may_send_and_read_the_needed_headers(client: AsyncClient) -> None:
    origin = {"Origin": "http://localhost:3000"}
    asked = {"Access-Control-Request-Method": "PATCH"}
    asked["Access-Control-Request-Headers"] = "content-type,if-match,idempotency-key"
    response = await client.options("/api/v1/workflows", headers=origin | asked)
    assert response.status_code == 200
    response = await client.get("/api/v1/health", headers=origin)
    assert {"ETag", "Location"} <= set(
        response.headers["access-control-expose-headers"].split(", ")
    )


def test_cursors_survive_and_belong_to_one_kind_of_list() -> None:
    position = (datetime(2026, 1, 2, 3, 4, 5, 678901, UTC), uuid4())
    cursor = encode_cursor(*position)
    assert decode_cursor(cursor, tuple[Moment, UUID]) == position
    with pytest.raises(RequestValidationError):
        decode_cursor(cursor, tuple[Number])


async def test_only_a_few_large_requests_are_handled_at_once(
    app: FastAPI, client: AsyncClient
) -> None:
    large = b'{"name": "' + b"x" * LARGE_BYTES + b'"}'
    app.state.large_requests = MAX_LARGE_REQUESTS - 1
    for _ in range(2):  # The place is free again after the answer.
        response = await client.post("/api/v1/workflows", content=large, headers=JSON)
        assert response.status_code == 422
    app.state.large_requests = MAX_LARGE_REQUESTS
    response = await client.post("/api/v1/workflows", content=large, headers=JSON)
    assert (response.status_code, response.headers["retry-after"]) == (503, "2")
    assert response.json()["error"]["code"] == "too_many_large_requests"
    small = await client.post("/api/v1/workflows", content=b"{}", headers=JSON)
    assert small.status_code == 422
    assert app.state.large_requests == MAX_LARGE_REQUESTS
