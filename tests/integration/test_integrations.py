"""Credentials, webhooks and the HTTP nodes, with a real PostgreSQL, Redis and processes.

The service outside is a server of the test, on this machine. Nothing real is called.
"""

import asyncio
import json
import time
from collections.abc import Iterator
from typing import Any
from uuid import uuid4

import pytest
from conftest import Stack
from cryptography.fernet import Fernet
from engines import Runs, running, workflow
from helpers import create, match, publish, published, start
from httpx import ASGITransport, AsyncClient, Response
from processes import Cluster, Member, eventually
from service import Answer, Service, as_json, local_service

from flowforge_api.config import ApiSettings
from flowforge_api.main import create_app
from flowforge_api.webhooks import signature
from flowforge_engine.config import EngineSettings

# In this order: the settings have to be there before the API of `runs` starts.
pytestmark = pytest.mark.usefixtures(
    "nothing_remains", "connectors_enabled", "retries_enabled", "nothing_left_over"
)

TOKEN = "tok-3f9a1c-very-secret"


@pytest.fixture
def connectors_enabled(stack: Stack, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(stack.environment, "CREDENTIALS_KEY", Fernet.generate_key().decode())
    monkeypatch.setitem(stack.environment, "CONNECTOR_ALLOWED_PRIVATE_HOSTS", "127.0.0.1")


@pytest.fixture
async def nothing_left_over(runs: Runs) -> None:
    await runs.rows("TRUNCATE credentials, webhooks CASCADE")


@pytest.fixture
def service() -> Iterator[Service]:
    with local_service() as running_service:
        yield running_service


def http(name: str, kind: str, **settings: Any) -> dict[str, Any]:
    return {"id": name, "type": kind, "type_version": 1, "name": name, "settings": settings}


def one_step(step: dict[str, Any], **more: Any) -> dict[str, Any]:
    return workflow(step, edges=[f"start {step['id']}"], **more)


async def credential(api: AsyncClient, **changes: Any) -> str:
    body = {"name": "Shop", "kind": "bearer", "secret": TOKEN, "allowed_hosts": ["127.0.0.1"]}
    created = await api.post("/credentials", json=body | changes)
    assert created.status_code == 201, created.text
    assert TOKEN not in created.text
    return str(created.json()["id"])


async def hook(api: AsyncClient, workflow_id: str, **body: Any) -> dict[str, Any]:
    created = await api.post(f"/workflows/{workflow_id}/webhooks", json={"name": "Orders"} | body)
    assert created.status_code == 201, created.text
    return dict(created.json())


async def deliver(  # noqa: PLR0913 - the parts of a request
    api: AsyncClient,
    webhook: dict[str, Any],
    body: bytes,
    delivery: str = "d-1",
    *,
    age: int = 0,
    secret: str | None = None,
) -> Response:
    stamp = str(int(time.time()) - age)
    headers = {
        "X-FlowForge-Timestamp": stamp,
        "X-FlowForge-Delivery": delivery,
        "X-FlowForge-Signature": signature(secret or webhook["secret"], stamp, delivery, body),
    }
    path = webhook["path"].removeprefix("/api/v1")
    return await api.post(path, content=body, headers=headers)


async def everything_saved(runs: Runs) -> str:
    """Every row of every table, as text."""
    tables = await runs.rows("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
    saved = []
    for (table,) in tables:
        saved += await runs.rows(f"SELECT t::text FROM {table} AS t")  # noqa: S608 - our names
    return "\n".join(row[0] for row in saved)


async def test_a_signed_webhook_leads_to_a_mapped_request_and_a_recorded_outcome(
    runs: Runs, cluster: Cluster, service: Service, capsys: pytest.CaptureFixture[str]
) -> None:
    """The demonstration: webhook, validated workflow, request with a credential, result."""
    await cluster.orchestrator()
    worker = await cluster.worker("w")
    key = await credential(runs.api)
    send = http(
        "send",
        "http.send",
        url=f"{service.url}/invoices",
        body_fields={"customer": "order.customer", "amount": "order.total"},
        credential=key,
    )
    workflow_id = await published(runs.api, one_step(send))
    webhook = await hook(runs.api, workflow_id)
    body = json.dumps({"order": {"customer": "Example Ltd", "total": 1250}}).encode()
    service.answer = lambda got: as_json({"id": "inv-7", "echo": got.headers["authorization"]}, 201)

    accepted = await deliver(runs.api, webhook, body)
    assert accepted.status_code == 202, accepted.text
    run_id = accepted.json()["run_id"]
    assert await runs.finish(run_id) == "succeeded"
    (got,) = service.received
    assert json.loads(got.body) == {"customer": "Example Ltd", "amount": 1250}
    assert got.headers["authorization"] == f"Bearer {TOKEN}"
    assert got.headers["idempotency-key"] == f"{run_id}/send"
    output = (await runs.outputs(run_id))["send"]
    assert (output["status"], output["body"]) == (201, {"id": "inv-7", "echo": "Bearer ***"})

    # The same delivery again, and a while later: the same run, and nothing is sent twice.
    for age in (0, 200):
        again = await deliver(runs.api, webhook, body, age=age)
        assert (again.status_code, again.json()) == (202, {"run_id": run_id})
    other = await deliver(runs.api, webhook, b'{"order": {}}')
    assert (other.status_code, other.json()["error"]["code"]) == (409, "idempotency_key_reused")
    replayed = await deliver(runs.api, webhook, body, age=301)
    assert replayed.status_code == 401
    assert len(service.received) == 1

    listed = (await runs.api.get(f"/webhooks/{webhook['id']}/deliveries")).json()["items"]
    assert [(one["delivery_id"], one["run_id"], one["state"]) for one in listed] == [
        ("d-1", run_id, "succeeded")
    ]
    assert (await runs.read(run_id))["trigger"] == "webhook"
    spoofed = await runs.api.post(
        f"/workflows/{workflow_id}/runs",
        json={},
        headers={"Idempotency-Key": f"hook:{webhook['id']}:d-2"},
    )
    assert spoofed.status_code == 422

    # Neither secret is in the database, in an answer or in a log.
    answers = ""
    for path in (
        "/credentials",
        f"/credentials/{key}",
        "/webhooks",
        f"/webhooks/{webhook['id']}",
        f"/runs/{run_id}",
        f"/runs/{run_id}/steps/send",
        f"/workflows/{workflow_id}/versions/1",
    ):
        answers += (await runs.api.get(path)).text
    logs = worker.output.read_text() + capsys.readouterr().out
    for secret in (TOKEN, webhook["secret"]):
        assert secret not in await everything_saved(runs)
        assert secret not in answers
        assert secret not in logs


async def test_who_may_not_use_a_webhook(runs: Runs) -> None:
    workflow_id = await published(runs.api)
    webhook = await hook(runs.api, workflow_id, max_body_bytes=20)
    unknown = webhook | {"path": f"/api/v1/hooks/{uuid4()}"}
    refused = [
        await deliver(runs.api, webhook, b"{}", secret="wrong"),
        await deliver(runs.api, unknown, b"{}"),
        await runs.api.post(webhook["path"].removeprefix("/api/v1"), content=b"{}"),
        await deliver(runs.api, webhook, b"{}", delivery="x" * 101),
    ]
    disabled = await runs.api.patch(f"/webhooks/{webhook['id']}", json={"enabled": False})
    assert disabled.json()["enabled"] is False
    refused.append(await deliver(runs.api, webhook, b"{}"))
    errors = [(one.status_code, one.json()["error"] | {"request_id": None}) for one in refused]
    assert errors == [errors[0]] * len(errors)
    assert errors[0][0] == 401

    await runs.api.patch(f"/webhooks/{webhook['id']}", json={"enabled": True})
    for body, status in ((b"[1]", 400), (b"{", 400), (b'{"a": "' + b"x" * 20 + b'"}', 413)):
        assert (await deliver(runs.api, webhook, body)).status_code == status
    rotated = (await runs.api.post(f"/webhooks/{webhook['id']}/rotate")).json()
    assert rotated["secret"] != webhook["secret"]
    assert (await deliver(runs.api, webhook, b"{}")).status_code == 401
    # Twice at the same moment: one run.
    both = await asyncio.gather(*(deliver(runs.api, rotated, b"{}") for _ in range(2)))
    assert [one.status_code for one in both] == [202, 202]
    assert both[0].json() == both[1].json()
    assert len(await runs.rows("SELECT id FROM runs")) == 1

    draft_only = await create(runs.api)
    unpublished = await hook(runs.api, draft_only["id"])
    answer = await deliver(runs.api, unpublished, b"{}")
    assert answer.json()["error"]["code"] == "workflow_not_published"


async def test_credentials(runs: Runs, settings: ApiSettings, engine_database: str) -> None:
    key = await credential(runs.api)
    mistakes: list[dict[str, Any]] = [
        {"secret": "line\r\nbreak"},
        {"allowed_hosts": []},
        {"allowed_hosts": ["http://example.com"]},
        {"kind": "basic"},
        {"kind": "api_key", "header": "Host"},
    ]
    for wrong in mistakes:
        body = {"name": "x", "kind": "bearer", "secret": TOKEN, "allowed_hosts": ["a.test"]} | wrong
        refused = await runs.api.post("/credentials", json=body)
        assert refused.status_code == 422, wrong
        assert TOKEN not in refused.text

    uses = one_step(http("read", "http.fetch", url="https://example.com/", credential=key))
    replaced = await runs.api.put(f"/credentials/{key}/secret", json={"secret": "another-one"})
    assert replaced.json()["allowed_hosts"] == ["127.0.0.1"]
    assert (await runs.api.delete(f"/credentials/{key}")).status_code == 204
    assert (await runs.api.get(f"/credentials/{key}")).json()["disabled_at"]
    assert await runs.rows("SELECT secret FROM credentials") == [(None,)]
    again = await runs.api.put(f"/credentials/{key}/secret", json={"secret": "x"})
    assert again.json()["error"]["code"] == "credential_disabled"

    draft = await create(runs.api, uses)
    checked = (await runs.api.post(f"/workflows/{draft['id']}/validate")).json()
    assert [issue["code"] for issue in checked["issues"]] == ["unknown_credential"]
    refused = await runs.api.post(f"/workflows/{draft['id']}/publish", headers=match(1))
    assert refused.json()["error"]["code"] == "invalid_workflow"
    working = await credential(runs.api)
    uses["nodes"][1]["settings"]["credential"] = working
    await publish(runs.api, await create(runs.api, uses))

    without = settings.model_copy(update={"credentials_key": None, "postgres_db": engine_database})
    app = create_app(without)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test/api/v1") as api,
    ):
        refused = await api.post("/credentials", json={})
        assert refused.json()["error"]["code"] == "credentials_not_configured"
        assert (await api.post(f"/hooks/{uuid4()}", content=b"{}")).status_code == 503
        assert (await api.get("/credentials")).status_code == 200  # Everything else works.
        await published(api)


async def test_failures_of_the_service(
    runs: Runs, engine_settings: EngineSettings, service: Service
) -> None:
    """429 is waited for as long as the service asks. An error after sending leaves a doubt."""
    retry = {"max_retries": 2, "initial_delay_seconds": 1, "jitter": "none"}
    answers = iter([Answer(429, headers={"Retry-After": "2"}), Answer()])
    service.answer = lambda _: next(answers)
    read = http("read", "http.fetch", url=service.url) | {"retry": retry}
    async with running(engine_settings):
        run_id = await runs.submit(one_step(read))
        assert await runs.finish(run_id) == "succeeded"
        waited = await runs.rows(
            "SELECT extract(epoch FROM b.started_at - a.finished_at)::float FROM step_attempts a, "
            "step_attempts b WHERE a.attempt = 1 AND b.attempt = 2 AND a.run_id = b.run_id"
        )
        assert waited[0][0] >= 3  # The 2 seconds of the service, and 1 of the policy.

        for status, code, reason in (
            (500, "service_failed", "outcome_unknown"),
            (401, "authentication_failed", "permanent"),
            (429, "rate_limited", "not_in_policy"),
        ):
            service.answer = lambda _, status=status: Answer(status)  # type: ignore[misc]
            sent = len(service.received)
            run_id = await runs.submit(one_step(http("send", "http.send", url=service.url)))
            assert await runs.finish(run_id) == "failed"
            attempt = (await runs.step(run_id, "send"))["last_attempt"]
            assert (attempt["error"]["code"], attempt["reason"]) == (code, reason)
            assert len(service.received) == sent + 1

        service.answer = lambda _: Answer(delay=2)
        slow = http("send", "http.send", url=service.url, timeout_seconds=1)
        run_id = await runs.submit(one_step(slow))
        assert await runs.finish(run_id) == "failed"
        attempt = (await runs.step(run_id, "send"))["last_attempt"]
        assert (attempt["error"]["code"], attempt["reason"]) == ("timeout", "outcome_unknown")


async def test_cancelling_ends_the_request(
    runs: Runs, engine_settings: EngineSettings, service: Service
) -> None:
    service.answer = lambda got: Answer(delay=8 if got.path == "/slow" else 0)
    one_place = engine_settings.model_copy(
        update={"engine_concurrency": 1, "engine_step_timeout_seconds": 30}
    )
    slow = http("read", "http.fetch", url=f"{service.url}/slow", timeout_seconds=20)
    async with running(one_place):
        run_id = await runs.submit(one_step(slow))
        await eventually(lambda: bool(service.received))
        assert (await runs.api.post(f"/runs/{run_id}/cancel")).status_code == 200
        quick = one_step(http("read", "http.fetch", url=service.url))
        began = time.monotonic()
        other = await published(runs.api, quick)
        started = await start(runs.api, other)
        assert await runs.finish(started["id"]) == "succeeded"
        # The only place is free long before the slow service answers.
        assert time.monotonic() - began < 5
    assert await runs.finish(run_id) == "cancelled"


async def test_a_worker_that_dies_while_sending_leaves_a_doubt(
    runs: Runs, cluster: Cluster, service: Service
) -> None:
    service.answer = lambda _: Answer(delay=3)
    await cluster.orchestrator()
    first: Member = await cluster.worker("first")
    run_id = await runs.submit(one_step(http("send", "http.send", url=service.url)))
    await eventually(lambda: len(service.received) == 1)
    await first.kill()
    await cluster.worker("second")
    assert await runs.finish(run_id) == "failed"
    attempt = (await runs.step(run_id, "send"))["last_attempt"]
    assert (attempt["outcome"], attempt["reason"]) == ("failed", "outcome_unknown")
    assert attempt["error"]["code"] == "outcome_unknown"
    assert len(service.received) == 1
