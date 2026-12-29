from collections.abc import Iterator
from typing import Any
from uuid import uuid4

import jwt
import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute, iter_route_contexts
from httpx import AsyncClient
from pydantic import ValidationError

from flowforge_api import auth
from flowforge_api.auth import PUBLIC, RULES, Limiter, issue_token, required_role
from flowforge_api.config import ApiSettings
from flowforge_shared.tables import Role

SECRET = "a-signing-key-only-for-these-tests"


@pytest.fixture
def settings(settings: ApiSettings) -> ApiSettings:
    return ApiSettings.model_validate(
        settings.model_dump() | {"api_auth_enabled": True, "api_auth_secret": SECRET}
    )


def _operations(app: FastAPI) -> Iterator[str]:
    for context in iter_route_contexts(app.routes):
        if isinstance(route := context.original_route, APIRoute):
            path = (context.path_format or "").removeprefix("/api/v1")
            yield from (f"{method} {path}" for method in route.methods or ())


async def test_every_request_needs_a_sign_in_unless_it_is_public(
    app: FastAPI, client: AsyncClient
) -> None:
    operations = set(_operations(app))
    assert len(operations) > 40
    for operation in operations - PUBLIC:
        method, path = operation.split(" ")
        for name in ("workflow_id", "run_id", "schedule_id", "user_id"):
            path = path.replace(f"{{{name}}}", str(uuid4()))
        path = path.replace("{version}", "1").replace("{node_id}", "a")
        response = await client.request(method, f"/api/v1{path}")
        assert response.status_code == 401, operation
        assert response.json()["error"]["code"] == "not_signed_in"


async def test_the_rules_name_only_requests_that_exist(app: FastAPI) -> None:
    named = PUBLIC.union(*RULES.values())
    assert named <= set(_operations(app))


async def test_changes_are_for_administrators_until_a_rule_says_otherwise(app: FastAPI) -> None:
    found = {name: required_role(name) for name in _operations(app)}
    assert {name for name, role in found.items() if role is Role.ADMIN} == {
        "GET /users",
        "POST /users",
        "PATCH /users/{user_id}",
        "GET /audit",
        "POST /runs/{run_id}/empty",
        "POST /credentials",
        "PUT /credentials/{credential_id}/secret",
        "DELETE /credentials/{credential_id}",
    }
    assert required_role("DELETE /something/new") is Role.ADMIN


def _forged(**changes: Any) -> str:
    claims = {"sub": str(uuid4()), "sid": str(uuid4()), "iss": "flowforge", "iat": 1, "exp": 2**33}
    return jwt.encode(claims | changes, SECRET, algorithm="HS256")


async def test_tokens_that_are_not_ours_are_refused(
    client: AsyncClient, settings: ApiSettings
) -> None:
    good = issue_token(settings, uuid4(), uuid4())
    unsigned = jwt.encode(jwt.decode(good, options={"verify_signature": False}), "", "none")
    other_key = jwt.encode({"sub": "x"}, "another-signing-key-of-32-characters", "HS256")
    bad = [
        unsigned,
        other_key,
        good[:-4] + "AAAA",
        _forged(exp=1),
        _forged(iss="x"),
        _forged(sub="x"),
    ]
    for token in bad:
        response = await client.get("/api/v1/runs", headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 401, token
    # A real one gets as far as the database, which these tests don't have.
    response = await client.get("/api/v1/runs", headers={"Authorization": f"Bearer {good}"})
    assert response.status_code == 503


async def test_another_website_cannot_use_the_cookie(client: AsyncClient) -> None:
    for path in ("sign-in", "refresh", "sign-out"):
        response = await client.post(
            f"/api/v1/auth/{path}", headers={"Origin": "http://evil.example"}, json={}
        )
        assert response.json()["error"]["code"] == "origin_not_allowed"


def test_the_limiter(monkeypatch: pytest.MonkeyPatch) -> None:
    now = 100.0
    monkeypatch.setattr(auth, "monotonic", lambda: now)
    limiter = Limiter(2, 10)
    for _ in range(2):
        assert limiter.wait("a") == 0
        limiter.add("a")
    assert limiter.wait("a") == 10
    assert limiter.wait("b") == 0
    now = 110.0
    assert limiter.wait("a") == 0
    limiter.add("a")
    assert limiter.wait("a") == 0
    monkeypatch.setattr(Limiter, "MOST", 3)
    for number in range(10):
        limiter.add(str(number))
    assert len(limiter._seen) == 3


@pytest.mark.parametrize(
    ("changes", "problem"),
    [
        ({"api_auth_secret": "short"}, "needs 32 characters"),
        ({"environment": "production", "api_auth_enabled": False}, "refused in production"),
        ({"environment": "production", "api_cookie_secure": False}, "refused in production"),
        (
            {"environment": "production", "api_auth_secret": "dev_only_" + "x" * 32},
            "refused in production",
        ),
        (
            {"environment": "production", "cors_origins": ("http://flow.example.com",)},
            "CORS_ORIGINS needs https",
        ),
    ],
)
def test_unsafe_settings_are_refused(
    settings: ApiSettings, changes: dict[str, Any], problem: str
) -> None:
    with pytest.raises(ValidationError, match=problem):
        ApiSettings.model_validate(settings.model_dump() | changes)


async def test_answers_carry_the_headers_that_protect_browsers(client: AsyncClient) -> None:
    headers = (await client.get("/api/v1/health")).headers
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["cache-control"] == "no-store"
    assert headers["content-security-policy"].startswith("default-src 'none'")
