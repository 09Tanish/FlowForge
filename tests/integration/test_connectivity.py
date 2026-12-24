import asyncio

from sqlalchemy import text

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


def test_a_connection_that_ended_is_replaced(settings: ApiSettings) -> None:
    """Nobody notices that PostgreSQL has closed the connections in the pool."""

    async def run() -> None:
        engine = create_engine(settings)
        others = (
            "FROM pg_stat_activity WHERE application_name = 'flowforge' AND pid <> pg_backend_pid()"
        )
        async with engine.connect() as one, engine.connect() as two:
            assert await one.scalar(text(f"SELECT count(*) {others}")) == 1
            await one.execute(text(f"SELECT pg_terminate_backend(pid) {others}"))
            assert two
        for _ in range(3):
            await asyncio.sleep(0.1)
            await ping_database(engine)
        await engine.dispose()

    asyncio.run(run())


def test_redis_accepts_commands(settings: ApiSettings) -> None:
    async def run() -> None:
        async with create_redis(settings) as client:
            await ping_redis(client)

    asyncio.run(run())
