"""PostgreSQL connectivity and the declarative base of the tables."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import MetaData, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from flowforge_core.serialization import canonical_json
from flowforge_shared.config import Settings


class Base(DeclarativeBase):
    # Explicit names let Alembic alter or drop constraints later.
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(column_0_label)s",
            "uq": "uq_%(table_name)s_%(column_0_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
            "pk": "pk_%(table_name)s",
        }
    )


def create_engine(settings: Settings) -> AsyncEngine:
    """Create a pool. It connects on first use, so the API can start before PostgreSQL."""
    return create_async_engine(
        settings.database_url,
        pool_pre_ping=True,
        hide_parameters=True,
        json_serializer=canonical_json,
        connect_args={"timeout": settings.dependency_timeout_seconds},
    )


async def ping_database(engine: AsyncEngine) -> None:
    async with engine.connect() as connection:
        await connection.execute(text("SELECT 1"))


@asynccontextmanager
async def transaction(engine: AsyncEngine, timeout_seconds: float) -> AsyncIterator[AsyncSession]:
    """Commit when the block ends, or roll everything back if it raises or takes too long."""
    async with (
        asyncio.timeout(timeout_seconds),
        AsyncSession(engine, expire_on_commit=False) as session,
        session.begin(),
    ):
        yield session


def is_unavailable(error: Exception) -> bool:
    """Whether PostgreSQL didn't answer, as opposed to refusing something."""
    if not isinstance(error, DBAPIError):
        return isinstance(error, OSError)  # Includes TimeoutError.
    # Classes of PostgreSQL's error codes: connection, too few resources, server shutting down.
    code = getattr(error.orig, "sqlstate", None) or ""
    return error.connection_invalidated or code[:2] in ("08", "53", "57")
