import asyncio

from flowforge_api.config import ApiSettings
from flowforge_shared.database import create_engine, ping_database
from flowforge_shared.redis import create_redis, ping_redis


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
