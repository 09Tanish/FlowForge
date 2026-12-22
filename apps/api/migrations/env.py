"""Alembic environment. The database address comes from the application settings."""

import asyncio

from alembic import context
from sqlalchemy import Connection, func, select

import flowforge_shared.tables  # noqa: F401 - Alembic compares the models with the database
from flowforge_shared.config import Settings, load_settings
from flowforge_shared.database import Base, create_engine
from flowforge_shared.logging import configure_logging

# Any number works, as long as nothing else in this database uses it.
MIGRATION_LOCK = 7_240_001


def run_migrations(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=Base.metadata)
    with context.begin_transaction():
        # Simultaneous upgrades wait here, then find nothing left to do. The lock ends with the
        # transaction, so a migration that needs autocommit_block() gives it up early.
        connection.execute(select(func.pg_advisory_xact_lock(MIGRATION_LOCK)))
        context.run_migrations()


async def run_online() -> None:
    engine = create_engine(load_settings(Settings))
    try:
        async with engine.connect() as connection:
            await connection.run_sync(run_migrations)
    finally:
        await engine.dispose()


if context.is_offline_mode():
    raise SystemExit("Offline SQL generation is not supported.")

configure_logging()
asyncio.run(run_online())
