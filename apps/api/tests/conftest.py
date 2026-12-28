from collections.abc import AsyncIterator

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from flowforge_api.config import ApiSettings
from flowforge_api.main import create_app

ORIGIN = "http://localhost:3000"
PASSWORD = "unit-test-s3cret"


@pytest.fixture
def settings() -> ApiSettings:
    """Point at closed ports, so both dependencies are really unreachable."""
    return ApiSettings(
        environment="test",
        cors_origins=(ORIGIN,),
        postgres_host="127.0.0.1",
        postgres_port=1,
        postgres_user="user",
        postgres_password=PASSWORD,
        postgres_db="db",
        redis_host="127.0.0.1",
        redis_port=1,
        redis_password=PASSWORD,
        api_auth_enabled=False,  # test_auth.py is about it.
        dependency_timeout_seconds=0.5,
    )


@pytest.fixture
def app(settings: ApiSettings) -> FastAPI:
    return create_app(settings)


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http,
    ):
        yield http
