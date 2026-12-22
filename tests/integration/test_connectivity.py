import asyncio

import pytest
from conftest import Stack

from flowforge_api.config import Settings
from flowforge_api.database import create_engine, ping_database
from flowforge_api.redis import create_redis, ping_redis


@pytest.fixture
def settings(stack: Stack, monkeypatch: pytest.MonkeyPatch) -> Settings:
    for name, value in stack.environment.items():
        monkeypatch.setenv(name, value)
    return Settings()


def test_postgres_accepts_queries(settings: Settings) -> None:
    async def run() -> None:
        engine = create_engine(settings)
        try:
            await ping_database(engine)
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_redis_accepts_commands(settings: Settings) -> None:
    async def run() -> None:
        async with create_redis(settings) as client:
            await ping_redis(client)

    asyncio.run(run())
