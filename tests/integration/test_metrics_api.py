"""What the API measures, with the real PostgreSQL."""

import asyncio
import socket
import urllib.request
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import pytest
from helpers import content, create, match, pages, publish, published
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from flowforge_api import workflows
from flowforge_api.config import ApiSettings
from flowforge_api.main import create_app

PUBLISHED = "flowforge_workflow_versions_published_total"
Scrape = Callable[[], Awaitable[dict[str, float]]]


@pytest.fixture
def port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


@pytest.fixture
async def measured(settings: ApiSettings, port: int) -> AsyncIterator[AsyncClient]:
    app = create_app(settings.model_copy(update={"metrics_port": port}))
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test/api/v1") as http,
    ):
        yield http


@pytest.fixture
def scrape(port: int) -> Scrape:
    def ask() -> dict[str, float]:
        address = f"http://127.0.0.1:{port}/metrics"
        with urllib.request.urlopen(address, timeout=5) as answer:
            lines = answer.read().decode().splitlines()
        return {
            name: float(value)
            for name, _, value in (line.rpartition(" ") for line in lines if line[0] != "#")
        }

    return lambda: asyncio.to_thread(ask)


async def test_a_version_is_counted_once_and_only_if_it_exists(
    measured: AsyncClient, scrape: Scrape
) -> None:
    assert (await scrape())[PUBLISHED] == 0
    workflow = await create(measured)
    url = f"/workflows/{workflow['id']}"
    empty = await create(measured, {"name": "Empty"})
    refused = await measured.post(f"/workflows/{empty['id']}/publish", headers=match(1))
    assert refused.status_code == 422
    assert (await scrape())[PUBLISHED] == 0
    # The same request again, and at the same time.
    answers = await asyncio.gather(
        *(measured.post(f"{url}/publish", headers=match(1)) for _ in range(5))
    )
    assert sorted(answer.status_code for answer in answers) == [201, 412, 412, 412, 412]
    assert (await scrape())[PUBLISHED] == 1
    draft = (await measured.get(url)).json()
    await publish(measured, draft)
    numbers = await scrape()
    assert numbers[PUBLISHED] == len(await pages(measured, f"{url}/versions")) == 2
    route = 'method="POST",route="/workflows/{workflow_id}/publish"'
    assert numbers[f'flowforge_http_request_seconds_count{{{route},status="2xx"}}'] == 2
    assert numbers[f'flowforge_http_request_seconds_count{{{route},status="4xx"}}'] == 5


@pytest.mark.parametrize("lost", [False, True], ids=["error", "lost connection"])
async def test_a_version_that_was_rolled_back_is_not_counted(
    measured: AsyncClient,
    scrape: Scrape,
    engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
    lost: bool,
) -> None:
    workflow = await create(measured)
    url = f"/workflows/{workflow['id']}"
    save = workflows._save

    async def fail(session: AsyncSession, *args: Any, **values: Any) -> None:
        await save(session, *args, **values)
        if not lost:
            raise RuntimeError("after everything was saved")
        # The handler reaches its end, and only the commit fails.
        own = await session.scalar(text("SELECT pg_backend_pid()"))
        async with engine.begin() as other:
            await other.execute(text("SELECT pg_terminate_backend(:own, 5000)"), {"own": own})

    with monkeypatch.context() as patch:
        patch.setattr(workflows, "_save", fail)
        answer = await measured.post(f"{url}/publish", headers=match(1))
    assert answer.status_code == (503 if lost else 500)
    assert await pages(measured, f"{url}/versions") == []
    assert (await scrape())[PUBLISHED] == 0
    await publish(measured, workflow)
    assert (await scrape())[PUBLISHED] == 1


async def test_the_answers_are_the_same_as_without_metrics(
    api: AsyncClient, measured: AsyncClient
) -> None:
    workflow = await published(api, content("same"))
    for path in ("/openapi.json", f"/workflows/{workflow}", "/workflows/nonsense", "/metrics"):
        plain, other = [
            await http.get(path, headers={"X-Request-ID": "same"}) for http in (api, measured)
        ]
        assert (plain.status_code, plain.content) == (other.status_code, other.content)
        assert plain.headers == other.headers
