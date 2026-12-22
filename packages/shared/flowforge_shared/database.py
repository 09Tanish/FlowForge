"""PostgreSQL connectivity and the declarative base of the tables."""

from sqlalchemy import MetaData, text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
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
