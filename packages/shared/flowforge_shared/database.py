"""PostgreSQL connectivity and the declarative base of the tables."""

import asyncio
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager
from typing import Any, Self

import asyncpg  # type: ignore[import-untyped]
from sqlalchemy import MetaData, event, text
from sqlalchemy.exc import DBAPIError, DisconnectionError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from flowforge_core.serialization import canonical_json
from flowforge_shared import metrics
from flowforge_shared.config import Settings

# The active orchestrator holds the advisory lock with this number. Any number that nothing else
# uses would do. Locks count for one database, so other installations on a server don't interfere.
LEADER_LOCK = 0x466C6F77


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


def create_engine(settings: Settings, name: str = "flowforge") -> AsyncEngine:
    """Create a pool. It connects on first use, so the API can start before PostgreSQL.

    PostgreSQL shows the name for each connection, in pg_stat_activity.
    """
    engine = create_async_engine(
        settings.database_url,
        pool_size=settings.database_pool_size,
        max_overflow=0,
        # Longer than a transaction may take. Its own limit then ends the waiting, with an error
        # that counts as "PostgreSQL didn't answer".
        pool_timeout=settings.database_timeout_seconds + 5,
        hide_parameters=True,
        json_serializer=canonical_json,
        connect_args={
            "timeout": settings.dependency_timeout_seconds,
            "server_settings": {
                "application_name": name,
                # This release knows where reused steps have their results. PostgreSQL lets nobody
                # else execute a recovery run: migration 0007 says why.
                "flowforge.recovery": "on",
                # A process that is frozen or cut off can't end its transaction any more, and its
                # locks would stop everybody else. PostgreSQL ends it after the same time.
                "idle_in_transaction_session_timeout": str(
                    int(settings.database_timeout_seconds * 1000)
                ),
            },
        },
    )
    event.listen(engine.sync_engine, "checkout", _check_connection)
    return engine


def _check_connection(connection: Any, _record: object, _proxy: object) -> None:
    """Replace a connection that has ended, such as after a restart of PostgreSQL.

    The pre-ping of SQLAlchemy asks PostgreSQL, with three more round trips for each transaction.
    The operating system knows it too. If the network is gone, both wait for the same time limit.
    """
    if connection.driver_connection.is_closed():
        raise DisconnectionError


async def ping_database(engine: AsyncEngine) -> None:
    async with engine.connect() as connection:
        await connection.execute(text("SELECT 1"))


@asynccontextmanager
async def transaction(
    engine: AsyncEngine, timeout_seconds: float, operation: str = "request"
) -> AsyncIterator[AsyncSession]:
    """Commit when the block ends, or roll everything back if it raises or takes too long.

    The operation is only for the metrics: one of metric_catalogue.OPERATIONS.
    """
    with metrics.unit_of(operation) as unit:
        async with (
            asyncio.timeout(timeout_seconds),
            AsyncSession(engine, expire_on_commit=False) as session,
            session.begin(),
        ):
            if unit:
                event.listen(session.sync_session, "after_commit", unit.commit, once=True)
            yield session


class OwnConnection:
    """One connection without a pool, for a lock that belongs to it. Every problem is an OSError."""

    def __init__(self, connection: Any) -> None:
        self._connection = connection

    @classmethod
    async def open(cls, settings: Settings, **server_settings: str) -> Self:
        with _as_os_error():
            return cls(
                await asyncpg.connect(
                    host=settings.postgres_host,
                    port=settings.postgres_port,
                    user=settings.postgres_user,
                    password=settings.postgres_password.get_secret_value(),
                    database=settings.postgres_db,
                    timeout=settings.dependency_timeout_seconds,
                    server_settings=server_settings,
                )
            )

    async def ask(self, question: str, *values: object, seconds: float) -> Any:
        with _as_os_error():
            return await self._connection.fetchval(question, *values, timeout=seconds)

    def when_closed(self, action: Callable[[], None]) -> None:
        self._connection.add_termination_listener(lambda _: action())

    async def close(self, seconds: float) -> None:
        """Say goodbye, or cut the connection if PostgreSQL doesn't answer in time."""
        try:
            with _as_os_error():
                await self._connection.close(timeout=seconds)
        except OSError:
            self._connection.terminate()


@contextmanager
def _as_os_error() -> Iterator[None]:
    try:
        yield
    except (asyncpg.PostgresError, asyncpg.InterfaceError) as error:
        raise ConnectionError(type(error).__name__) from error


def is_unavailable(error: Exception) -> bool:
    """Whether PostgreSQL didn't answer, as opposed to refusing something."""
    if not isinstance(error, DBAPIError):
        return isinstance(error, OSError)  # Includes TimeoutError.
    # Classes of PostgreSQL's error codes: connection, too few resources, server shutting down.
    code = getattr(error.orig, "sqlstate", None) or ""
    return error.connection_invalidated or code[:2] in ("08", "53", "57")


def is_locked(error: Exception) -> bool:
    """Whether the wait for a lock took longer than lock_timeout. The transaction is over then."""
    return isinstance(error, DBAPIError) and getattr(error.orig, "sqlstate", None) == "55P03"
