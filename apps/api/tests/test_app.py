import asyncio
import json
import re

import pytest
from fastapi import FastAPI, HTTPException
from httpx import AsyncClient

from flowforge_api.health import _check
from flowforge_shared.logging import configure_logging

from .conftest import ORIGIN, PASSWORD


async def test_health_needs_no_dependencies(client: AsyncClient) -> None:
    response = await client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": "0.1.0"}


async def test_ready_reports_unreachable_dependencies(
    client: AsyncClient, capsys: pytest.CaptureFixture[str]
) -> None:
    configure_logging()  # Point the log handler at the captured stdout.
    response = await client.get("/api/v1/ready")
    assert response.status_code == 503
    assert response.json() == {
        "status": "not_ready",
        "checks": {"postgres": "unavailable", "redis": "unavailable"},
    }
    logs = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    failed = {entry["dependency"] for entry in logs if "dependency" in entry}
    assert failed == {"postgres", "redis"}
    assert PASSWORD not in json.dumps(logs)


@pytest.mark.parametrize("broken", ["postgres", "redis"])
async def test_ready_checks_each_dependency_independently(
    broken: str, client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def succeed(_: object) -> None: ...

    working = {"postgres": "ping_redis", "redis": "ping_database"}[broken]
    monkeypatch.setattr(f"flowforge_api.health.{working}", succeed)
    response = await client.get("/api/v1/ready")
    assert response.status_code == 503
    assert [k for k, v in response.json()["checks"].items() if v == "unavailable"] == [broken]


async def test_request_id_is_kept_when_safe_and_replaced_otherwise(client: AsyncClient) -> None:
    kept = await client.get("/api/v1/health", headers={"X-Request-ID": "trace-1"})
    assert kept.headers["x-request-id"] == "trace-1"
    replaced = await client.get("/api/v1/health", headers={"X-Request-ID": 'bad" id'})
    assert len(replaced.headers["x-request-id"]) == 36


async def test_unknown_route_uses_the_error_shape(client: AsyncClient) -> None:
    response = await client.get("/api/v1/nope", headers={"X-Request-ID": "abc"})
    assert response.status_code == 404
    assert response.json() == {
        "error": {"code": "not_found", "message": "Not Found", "request_id": "abc"}
    }


async def test_validation_errors_name_fields_without_echoing_values(
    app: FastAPI, client: AsyncClient
) -> None:
    @app.get("/items")
    async def items(limit: int) -> int:
        return limit

    response = await client.get("/items", params={"limit": "hunter2"})
    assert response.status_code == 422
    assert response.json()["error"]["fields"][0].startswith("query.limit: ")
    assert "hunter2" not in response.text


async def test_unhandled_errors_hide_details(
    app: FastAPI, client: AsyncClient, capsys: pytest.CaptureFixture[str]
) -> None:
    configure_logging()  # Point the log handler at the captured stdout.

    @app.get("/boom")
    async def boom() -> None:
        raise RuntimeError("password=hunter2")

    response = await client.get("/boom", headers={"Origin": ORIGIN})
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "internal_server_error"
    # Without these two the browser could not read the error or quote its id.
    assert response.headers["access-control-allow-origin"] == ORIGIN
    assert response.headers["x-request-id"] == response.json()["error"]["request_id"]

    output = capsys.readouterr().out
    assert "hunter2" not in response.text + output
    assert "Traceback" not in output
    error = next(e for e in map(json.loads, output.splitlines()) if e["level"] == "ERROR")
    assert error["error"]["type"] == "RuntimeError"
    assert "test_app.py" in error["error"]["frames"][-1]
    assert error["request_id"] == response.headers["x-request-id"]


async def test_cors_allows_only_configured_origins(client: AsyncClient) -> None:
    allowed = await client.get("/api/v1/health", headers={"Origin": ORIGIN})
    assert allowed.headers["access-control-allow-origin"] == ORIGIN
    refused = await client.get("/api/v1/health", headers={"Origin": "http://evil.example"})
    assert "access-control-allow-origin" not in refused.headers


async def test_openapi_documents_every_endpoint(client: AsyncClient) -> None:
    schema = (await client.get("/api/v1/openapi.json")).json()
    operations = {
        f"{method.upper()} {path.removeprefix('/api/v1')}"
        for path, methods in schema["paths"].items()
        for method in methods
    }
    assert operations == {
        "GET /health",
        "GET /ready",
        "GET /operations",
        "GET /auth",
        "GET /auth/me",
        "PUT /auth/password",
        "POST /auth/sign-in",
        "POST /auth/refresh",
        "POST /auth/sign-out",
        "GET /users",
        "POST /users",
        "PATCH /users/{user_id}",
        "GET /audit",
        "POST /workflows",
        "GET /workflows",
        "GET /workflows/{workflow_id}",
        "PATCH /workflows/{workflow_id}",
        "POST /workflows/{workflow_id}/validate",
        "POST /workflows/{workflow_id}/publish",
        "GET /workflows/{workflow_id}/versions",
        "GET /workflows/{workflow_id}/versions/{version}",
        "POST /workflows/{workflow_id}/archive",
        "POST /workflows/{workflow_id}/runs",
        "GET /runs",
        "GET /runs/{run_id}",
        "POST /runs/{run_id}/cancel",
        "POST /runs/{run_id}/empty",
        "GET /runs/{run_id}/recovery",
        "POST /runs/{run_id}/recovery",
        "GET /runs/{run_id}/steps",
        "GET /runs/{run_id}/steps/{node_id}",
        "GET /runs/{run_id}/steps/{node_id}/attempts",
        "GET /runs/{run_id}/events",
        "GET /runs/{run_id}/timeline",
        "GET /node-types",
        "POST /workflows/{workflow_id}/schedules",
        "GET /schedules",
        "POST /schedules/preview",
        "GET /schedules/{schedule_id}",
        "PATCH /schedules/{schedule_id}",
        "DELETE /schedules/{schedule_id}",
        "POST /schedules/{schedule_id}/pause",
        "POST /schedules/{schedule_id}/resume",
        "GET /schedules/{schedule_id}/occurrences",
        "POST /credentials",
        "GET /credentials",
        "GET /credentials/{credential_id}",
        "PUT /credentials/{credential_id}/secret",
        "DELETE /credentials/{credential_id}",
        "POST /workflows/{workflow_id}/webhooks",
        "GET /webhooks",
        "GET /webhooks/{webhook_id}",
        "PATCH /webhooks/{webhook_id}",
        "POST /webhooks/{webhook_id}/rotate",
        "GET /webhooks/{webhook_id}/deliveries",
        "POST /hooks/{webhook_id}",
        "GET /failures",
        "GET /failures/{run_id}",
        "PUT /failures/{run_id}/review",
    }
    # Some bodies are described by hand, so every reference has to lead somewhere.
    names = set(re.findall(r'"#/components/schemas/([^"]+)"', json.dumps(schema)))
    assert names <= schema["components"]["schemas"].keys()
    for path in ("/api/v1/workflows", "/api/v1/workflows/{workflow_id}/runs"):
        assert "requestBody" in schema["paths"][path]["post"]
    assert "requestBody" in schema["paths"]["/api/v1/failures/{run_id}/review"]["put"]
    assert "503" in schema["paths"]["/api/v1/ready"]["get"]["responses"]
    assert (await client.get("/docs")).status_code == 200


async def test_a_check_ends_in_time_although_its_connection_does_not() -> None:
    """The driver waits once more for a connection that hangs. An answer mustn't."""
    cleaned = asyncio.Event()

    async def ping() -> None:
        try:
            await asyncio.sleep(60)
        finally:
            await asyncio.sleep(0.5)
            cleaned.set()

    began = asyncio.get_running_loop().time()
    assert await _check("postgres", ping(), 0.1) == "unavailable"
    assert asyncio.get_running_loop().time() - began < 0.4
    await asyncio.wait_for(cleaned.wait(), 2)


async def test_an_unusual_status_stays_as_it_is(app: FastAPI, client: AsyncClient) -> None:
    """F-11: a number without a name in the standard became a 500."""

    @app.get("/unusual")
    async def unusual() -> None:
        raise HTTPException(599, "Unusual.")

    response = await client.get("/unusual")
    assert response.status_code == 599
    assert response.json()["error"]["message"] == "Unusual."
