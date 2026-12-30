"""Signing in, roles and the audit log with the real database."""

import asyncio
import subprocess
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any
from uuid import uuid4

import pytest
from conftest import ROOT, Stack
from engines import chain
from httpx import ASGITransport, AsyncClient, Response

from flowforge_api.config import ApiSettings
from flowforge_api.main import create_app
from flowforge_api.sessions import COOKIE

FIRST, SECOND = "correct horse battery", "another long sentence"
WORKFLOW = chain(1)


@pytest.fixture
async def http(settings: ApiSettings) -> AsyncIterator[AsyncClient]:
    changes = {"api_auth_enabled": True, "api_auth_secret": "s" * 40, "api_cookie_secure": False}
    app = create_app(ApiSettings.model_validate(settings.model_dump() | changes))
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test/api/v1") as client,
    ):
        yield client


def create_admin(stack: Stack, name: str, password: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["python", "-m", "flowforge_api", "create-admin", name],
        cwd=ROOT,
        env={**stack.environment, "API_AUTH_SECRET": "s" * 40},
        input=password + "\n",
        capture_output=True,
        text=True,
        check=False,
    )


async def sign_in(http: AsyncClient, name: str, password: str) -> Response:
    http.cookies.clear()
    return await http.post("/auth/sign-in", json={"name": name, "password": password})


def bearer(answer: Response) -> dict[str, str]:
    return {"Authorization": f"Bearer {answer.json()['access_token']}"}


async def ready(http: AsyncClient, name: str) -> dict[str, str]:
    """Sign in for the first time, with the change of the password that it needs."""
    headers = bearer(await sign_in(http, name, FIRST))
    change = {"current": FIRST, "new": SECOND}
    answer = await http.put("/auth/password", json=change, headers=headers)
    assert answer.status_code == 204, answer.text
    return headers


@pytest.fixture
async def admin(http: AsyncClient, stack: Stack) -> tuple[str, dict[str, str]]:
    name = f"admin-{uuid4().hex[:8]}"
    made = create_admin(stack, name, FIRST)
    assert made.returncode == 0, made.stderr
    return name, await ready(http, name)


type Member = Callable[[str], Awaitable[tuple[str, str, dict[str, str]]]]


@pytest.fixture
def member(http: AsyncClient, admin: tuple[str, dict[str, str]]) -> Member:
    async def create(role: str) -> tuple[str, str, dict[str, str]]:
        name = f"{role}-{uuid4().hex[:8]}"
        body = {"name": name, "password": FIRST, "role": role}
        made = await http.post("/users", json=body, headers=admin[1])
        assert made.status_code == 201, made.text
        return made.json()["id"], name, await ready(http, name)

    return create


def code(answer: Response) -> Any:
    return answer.json()["error"]["code"]


def test_the_command_refuses_weak_passwords_and_taken_names(stack: Stack) -> None:
    name = f"admin-{uuid4().hex[:8]}"
    assert "12 to 128" in create_admin(stack, name, "short").stderr
    assert create_admin(stack, "Not A Name", FIRST).returncode == 1
    assert create_admin(stack, name, FIRST).returncode == 0
    assert "has this name already" in create_admin(stack, name, FIRST).stderr


async def test_a_new_user_chooses_a_password_first(http: AsyncClient, stack: Stack) -> None:
    name = f"admin-{uuid4().hex[:8]}"
    create_admin(stack, name, FIRST)
    assert (await http.get("/auth")).json() == {"enabled": True, "needs_first_user": False}
    first = await sign_in(http, name.upper(), FIRST)
    assert first.json()["must_change_password"]
    headers = bearer(first)
    assert code(await http.get("/runs", headers=headers)) == "password_change_required"
    for current, new, problem in (
        ("wrong", SECOND, "wrong_credentials"),
        (FIRST, "password1234", "weak_password"),
        (FIRST, FIRST, "weak_password"),
    ):
        body = {"current": current, "new": new}
        assert code(await http.put("/auth/password", json=body, headers=headers)) == problem
    body = {"current": FIRST, "new": SECOND}
    assert (await http.put("/auth/password", json=body, headers=headers)).status_code == 204
    assert (await http.get("/runs", headers=headers)).status_code == 200
    assert code(await sign_in(http, name, FIRST)) == "wrong_credentials"


async def test_wrong_names_and_passwords_get_the_same_answer_and_a_limit(
    http: AsyncClient, admin: tuple[str, dict[str, str]]
) -> None:
    unknown = await sign_in(http, f"nobody-{uuid4().hex[:8]}", FIRST)
    wrong = [await sign_in(http, admin[0], FIRST) for _ in range(10)]
    assert {(answer.status_code, code(answer)) for answer in [unknown, *wrong]} == {
        (401, "wrong_credentials")
    }
    limited = await sign_in(http, admin[0], SECOND)
    assert (limited.status_code, code(limited)) == (429, "too_many_requests")
    assert int(limited.headers["retry-after"]) > 800


async def test_the_cookie_is_replaced_and_a_copied_one_ends_the_session(
    http: AsyncClient, admin: tuple[str, dict[str, str]], stack: Stack
) -> None:
    answer = await sign_in(http, admin[0], SECOND)
    cookie = answer.headers["set-cookie"]
    assert all(part in cookie for part in ("HttpOnly", "SameSite=strict", "Path=/api/v1/auth"))
    old = http.cookies[COOKIE]
    renewed = await http.post("/auth/refresh")
    assert renewed.status_code == 200
    assert http.cookies[COOKIE] != old
    current = http.cookies[COOKIE]

    async def with_cookie(value: str) -> Response:
        http.cookies.clear()
        return await http.post("/auth/refresh", headers={"Cookie": f"{COOKIE}={value}"})

    # The second tab came a moment later.
    assert (await with_cookie(old)).status_code == 200
    session = old.partition(".")[0]
    stack.query(
        f"UPDATE user_sessions SET renewed_at = now() - interval '1 minute' WHERE id = '{session}'"  # noqa: S608 - our own ID
    )
    assert (await with_cookie(old)).status_code == 401
    assert (await with_cookie(current)).status_code == 401, "the session has ended"
    assert (await http.get("/runs", headers=bearer(renewed))).status_code == 401
    assert old not in stack.query("SELECT string_agg(token_hash, ' ') FROM user_sessions")


async def test_signing_out_ends_the_token_at_once(
    http: AsyncClient, admin: tuple[str, dict[str, str]]
) -> None:
    headers = bearer(await sign_in(http, admin[0], SECOND))
    assert (await http.get("/auth/me", headers=headers)).json()["name"] == admin[0]
    assert (await http.post("/auth/sign-out")).status_code == 204
    assert (await http.get("/auth/me", headers=headers)).status_code == 401
    assert (await http.get("/auth/me", headers=admin[1])).status_code == 200, "another session"


async def test_each_role_may_do_what_it_needs(http: AsyncClient, member: Member) -> None:
    _, _, editor = await member("editor")
    _, _, operator = await member("operator")
    _, _, viewer = await member("viewer")

    async def send(who: dict[str, str], method: str, path: str, body: object = None) -> int:
        key = {"Idempotency-Key": uuid4().hex}
        return (await http.request(method, path, json=body, headers=who | key)).status_code

    created = await http.post("/workflows", json=WORKFLOW, headers=editor)
    workflow = f"/workflows/{created.json()['id']}"
    for who in (viewer, operator):
        assert await send(who, "GET", workflow) == 200
        assert await send(who, "POST", "/workflows", WORKFLOW) == 403
        assert await send(who, "POST", f"{workflow}/validate") == 200
        assert await send(who, "POST", f"{workflow}/publish") == 403
    published = await http.post(
        f"{workflow}/publish", headers=editor | {"If-Match": created.headers["etag"]}
    )
    assert published.status_code == 201, published.text
    assert await send(viewer, "POST", f"{workflow}/runs", {"input": {}}) == 403
    assert await send(operator, "POST", f"{workflow}/runs", {"input": {}}) == 201
    assert await send(editor, "POST", f"{workflow}/runs", {"input": {}}) == 201
    for who in (viewer, operator, editor):
        assert await send(who, "POST", f"/runs/{uuid4()}/empty") == 403
        assert await send(who, "GET", "/users") == 403
        assert await send(who, "GET", "/audit") == 403


async def test_disabling_or_a_new_password_signs_somebody_out(
    http: AsyncClient, member: Member, admin: tuple[str, dict[str, str]]
) -> None:
    user_id, name, headers = await member("viewer")
    for change in ({"disabled": True}, {"disabled": False, "password": FIRST}):
        answer = await http.patch(f"/users/{user_id}", json=change, headers=admin[1])
        assert answer.status_code == 200, answer.text
        assert (await http.get("/runs", headers=headers)).status_code == 401
        headers = bearer(again) if (again := await sign_in(http, name, FIRST)).is_success else {}
    assert headers, "enabled again"


async def test_one_administrator_always_remains(
    http: AsyncClient, admin: tuple[str, dict[str, str]], stack: Stack
) -> None:
    stack.query(f"UPDATE users SET disabled_at = now() WHERE name <> '{admin[0]}'")  # noqa: S608 - our own name
    me = (await http.get("/auth/me", headers=admin[1])).json()["id"]
    for change in ({"disabled": True}, {"role": "viewer"}):
        assert code(await http.patch(f"/users/{me}", json=change, headers=admin[1])) == (
            "last_administrator"
        )
    second = f"admin-{uuid4().hex[:8]}"
    create_admin(stack, second, FIRST)
    others = await ready(http, second)
    other = (await http.get("/auth/me", headers=others)).json()["id"]
    # Each removes the other one at the same time.
    answers = await asyncio.gather(
        http.patch(f"/users/{other}", json={"role": "viewer"}, headers=admin[1]),
        http.patch(f"/users/{me}", json={"role": "viewer"}, headers=others),
    )
    assert sorted(answer.status_code for answer in answers)[0] == 200
    left = stack.query("SELECT count(*) FROM users WHERE role = 'admin' AND disabled_at IS NULL")
    assert int(left) >= 1


async def test_the_log_says_who_changed_what_and_never_the_content(
    http: AsyncClient, member: Member, admin: tuple[str, dict[str, str]], stack: Stack
) -> None:
    editor_id, editor_name, editor = await member("editor")
    created = await http.post("/workflows", json=WORKFLOW, headers=editor | {"X-Request-ID": "r1"})
    workflow_id = created.json()["id"]
    body = {"name": "Renamed to something private"}
    match = {"If-Match": created.headers["etag"]}
    assert (
        await http.patch(f"/workflows/{workflow_id}", json=body, headers=editor | match)
    ).is_success
    # A change that is refused leaves nothing, and neither does reading.
    await http.patch(f"/workflows/{workflow_id}", json=body, headers=editor | match)
    await http.get(f"/workflows/{workflow_id}", headers=editor)
    page = await http.get("/audit", params={"target_id": workflow_id}, headers=admin[1])
    entries = page.json()["items"]
    assert [entry["action"] for entry in entries] == ["update_draft", "create_workflow"]
    assert {(entry["user_id"], entry["user_name"]) for entry in entries} == {
        (editor_id, editor_name)
    }
    assert entries[1]["request_id"] == "r1"
    everything = stack.query("SELECT string_agg(a::text, ' ') FROM audit_log a")
    assert "private" not in everything
    assert FIRST not in everything
    first = await http.get("/audit", params={"limit": 1}, headers=admin[1])
    after = {"limit": 1, "cursor": first.json()["next_cursor"]}
    second = await http.get("/audit", params=after, headers=admin[1])
    assert second.json()["items"][0]["id"] < first.json()["items"][0]["id"]


async def test_a_person_cannot_flood_the_api(
    settings: ApiSettings, http: AsyncClient, admin: tuple[str, dict[str, str]]
) -> None:
    limiter = http._transport.app.state.request_limiter  # type: ignore[attr-defined]
    limiter.times = 1
    limiter._seen.clear()
    assert (await http.get("/runs", headers=admin[1])).status_code == 200
    limited = await http.get("/runs", headers=admin[1])
    assert (limited.status_code, code(limited)) == (429, "too_many_requests")
    assert (await http.get("/health")).status_code == 200
