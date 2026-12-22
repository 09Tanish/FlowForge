"""Alembic environment. The database address comes from the application settings."""

import asyncio

from alembic import context
from sqlalchemy import Connection

from flowforge_api.config import load_settings
from flowforge_api.database import Base, create_engine
from flowforge_api.logging import configure_logging


def run_migrations(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=Base.metadata)
    with context.begin_transaction():
        context.run_migrations()


async def run_online() -> None:
    engine = create_engine(load_settings())
    try:
        async with engine.connect() as connection:
            await connection.run_sync(run_migrations)
    finally:
        await engine.dispose()


if context.is_offline_mode():
    raise SystemExit("Offline SQL generation is not supported.")

configure_logging()
asyncio.run(run_online())
