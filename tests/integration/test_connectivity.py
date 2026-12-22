import asyncio

import pytest
from conftest import Stack

from flowforge_api.config import ApiSettings
from flowforge_api.redis import create_redis, ping_redis
from flowforge_shared.database import create_engine, ping_database


@pytest.fixture
def settings(stack: Stack, monkeypatch: pytest.MonkeyPatch) -> ApiSettings:
    for name, value in stack.environment.items():
        monkeypatch.setenv(name, value)
    return ApiSettings()


def test_postgres_accepts_queries(settings: ApiSettings) -> None:
    async def run() -> None:
        engine = create_engine(settings)
        try:
            await ping_database(engine)
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_redis_accepts_commands(settings: ApiSettings) -> None:
    async def run() -> None:
        async with create_redis(settings) as client:
            await ping_redis(client)

    asyncio.run(run())
