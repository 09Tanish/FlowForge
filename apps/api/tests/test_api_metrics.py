"""What the API measures about its requests. Both dependencies are unreachable here."""

import asyncio
import logging
import socket
import urllib.request
from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from prometheus_client.parser import text_string_to_metric_families

from flowforge_api.config import ApiSettings
from flowforge_api.main import create_app
from flowforge_shared import metrics

REQUESTS = "flowforge_http_request_seconds"
IN_PROGRESS = "flowforge_http_requests_in_progress"


@pytest.fixture
def url() -> str:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return f"http://127.0.0.1:{probe.getsockname()[1]}/metrics"


@pytest.fixture
def app(settings: ApiSettings, url: str) -> FastAPI:
    """Replaces the usual one, so that `client` belongs to an API that measures."""
    port = int(url.removesuffix("/metrics").rpartition(":")[2])
    return create_app(settings.model_copy(update={"metrics_port": port}))


async def scrape(url: str) -> str:
    def ask() -> str:
        with urllib.request.urlopen(url, timeout=5) as answer:  # noqa: S310 - our own
            return str(answer.read().decode())

    return await asyncio.to_thread(ask)


async def requests(url: str) -> dict[tuple[str, str, str], float]:
    """How many requests, by route, method and status."""
    return {
        (sample.labels["route"], sample.labels["method"], sample.labels["status"]): sample.value
        for family in text_string_to_metric_families(await scrape(url))
        for sample in family.samples
        if sample.name == f"{REQUESTS}_count"
    }


async def test_nothing_is_measured_without_a_port(settings: ApiSettings) -> None:
    app = create_app(settings)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http,
    ):
        assert not metrics.is_on()
        assert (await http.get("/api/v1/health")).status_code == 200
        assert (await http.get(f"/api/v1/runs/{uuid4()}")).status_code == 503
        assert app.state.requests_in_progress == 0


async def test_requests_are_counted_by_pattern_method_and_status(
    client: AsyncClient, url: str
) -> None:
    run = uuid4()
    for method, path, status in (
        ("GET", "/health", 200),
        ("GET", "/health", 200),
        ("GET", f"/runs/{run}", 503),
        ("GET", "/runs/not-an-id", 422),
        ("GET", "/runs/not-an-id/steps/customer-node", 422),
        ("PATCH", f"/workflows/{run}", 415),
    ):
        response = await client.request(method, f"/api/v1{path}")
        assert response.status_code == status, path
    assert await requests(url) == {
        ("/health", "GET", "2xx"): 2,
        ("/runs/{run_id}", "GET", "5xx"): 1,
        ("/runs/{run_id}", "GET", "4xx"): 1,
        ("/runs/{run_id}/steps/{node_id}", "GET", "4xx"): 1,
        ("/workflows/{workflow_id}", "PATCH", "4xx"): 1,
    }


async def test_what_a_caller_invents_never_becomes_a_label(client: AsyncClient, url: str) -> None:
    secret = f"secret-{uuid4()}"
    for method, path, status in (
        ("GET", f"/api/v1/nope/{secret}", 404),
        ("GET", f"/{secret}", 404),
        (secret.upper(), f"/{secret}", 404),
        ("DELETE", f"/api/v1/workflows/{secret}", 405),  # The path exists, but not with this.
        ("HEAD", "/api/v1/health", 405),
        ("GET", "/docs", 200),
        ("GET", "/api/v1/health/", 307),
    ):
        assert (await client.request(method, path)).status_code == status, path
    assert await requests(url) == {
        ("other", "GET", "4xx"): 2,
        ("other", "other", "4xx"): 2,
        ("other", "DELETE", "4xx"): 1,
        ("other", "GET", "2xx"): 2,
    }
    assert "secret" not in (await scrape(url)).lower()


async def test_an_error_of_the_api_is_5xx_and_a_client_that_left_is_not(
    app: FastAPI, client: AsyncClient, url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fail(*_: object, **__: object) -> None:
        raise RuntimeError("secret")

    path = f"/api/v1/workflows/{uuid4()}/runs"
    headers = {"Idempotency-Key": "k", "Content-Type": "application/json"}

    async def leave() -> dict[str, str]:
        return {"type": "http.disconnect"}

    async def nobody_listens(_: object) -> None: ...

    # What the server passes on if somebody hangs up while the body is being read.
    raw = [(name.lower().encode(), value.encode()) for name, value in headers.items()]
    scope = {"type": "http", "method": "POST", "path": path, "query_string": b"", "headers": raw}
    await app(scope, leave, nobody_listens)

    monkeypatch.setattr("flowforge_api.runs.read_json_object", fail)
    assert (await client.post(path, json={}, headers=headers)).status_code == 500
    route = "/workflows/{workflow_id}/runs"
    assert await requests(url) == {(route, "POST", "5xx"): 1, (route, "POST", "4xx"): 1}
    assert app.state.requests_in_progress == 0


@pytest.mark.parametrize("ending", ["cancelled", "broken", "silent"])
async def test_requests_in_progress_always_end(
    app: FastAPI, client: AsyncClient, url: str, ending: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Also without a complete answer, such as at a shutdown."""
    arrived, go_on = asyncio.Event(), asyncio.Event()

    async def endpoint(scope: Any, _: Any, send: Any) -> None:
        arrived.set()
        await go_on.wait()
        if ending == "broken":
            await send({"type": "http.response.start", "status": 200, "headers": []})
            raise RuntimeError("in the middle of the answer")

    app.add_route("/waiting", lambda _: endpoint)  # type: ignore[arg-type, return-value]
    request = asyncio.create_task(client.get("/waiting"))
    async with asyncio.timeout(5):
        await arrived.wait()
    assert f"{IN_PROGRESS} 1.0" in await scrape(url)
    if ending == "cancelled":
        request.cancel()
    go_on.set()
    with pytest.raises((asyncio.CancelledError, RuntimeError, AssertionError)):
        await request
    assert f"{IN_PROGRESS} 0.0" in await scrape(url)
    assert await requests(url) == {("other", "GET", "5xx"): 1}


async def test_every_route_has_its_pattern_and_the_contract_stays(
    app: FastAPI, client: AsyncClient, url: str, caplog: pytest.LogCaptureFixture
) -> None:
    """A new route is known without a list. Asking each one also shows that none is missing."""
    paths = (await client.get("/api/v1/openapi.json")).json()["paths"]
    for path, methods in paths.items():
        for method in methods:
            await client.request(method, path)  # The braces are a bad value or a missing thing.
    found = {(route, method) for route, method, _ in await requests(url)}
    assert found - {("other", "GET")} == {
        (path.removeprefix("/api/v1"), method.upper())
        for path, methods in paths.items()
        for method in methods
    }
    assert not any("metrics" in path for path in paths)
    assert (await client.get("/api/v1/metrics")).status_code == 404
    assert (await client.get("/metrics")).status_code == 404
    assert not [
        r
        for r in caplog.records
        if r.name == "flowforge_shared.metrics" and r.levelno > logging.INFO
    ]
