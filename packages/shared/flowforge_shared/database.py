"""PostgreSQL connectivity and the declarative base of the tables."""

import asyncio
import logging
import math
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager
from time import monotonic, perf_counter
from typing import Any, Self

import asyncpg  # type: ignore[import-untyped]
from sqlalchemy import AsyncAdaptedQueuePool, MetaData, event, text
from sqlalchemy.exc import DBAPIError, DisconnectionError, InvalidRequestError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Session
from sqlalchemy.pool import PoolProxiedConnection
from sqlalchemy.util import await_only

from flowforge_core.serialization import canonical_json
from flowforge_shared import metrics
from flowforge_shared.config import Settings

logger = logging.getLogger(__name__)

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

    PostgreSQL shows the name for each connection, in pg_stat_activity. The pool is only measured if
    the metrics are on by now.
    """
    engine = create_async_engine(
        settings.database_url,
        poolclass=_MeasuredPool if metrics.is_on() else _Pool,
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
    if metrics.is_on():
        _measure(engine)
    return engine


def _check_connection(connection: Any, _record: object, _proxy: object) -> None:
    """Replace a connection that has ended, such as after a restart of PostgreSQL.

    The pre-ping of SQLAlchemy asks PostgreSQL, with three more round trips for each transaction.
    The operating system knows it too. If the network is gone, both wait for the same time limit.
    """
    if connection.driver_connection.is_closed():
        raise DisconnectionError
    # For a few milliseconds, the driver knows that PostgreSQL has ended the connection and still
    # calls it open. Nothing works on it any more. So begin the transaction here, where another
    # connection can take over. SQLAlchemy would send the same BEGIN before the first statement.
    try:
        await_only(connection._start_transaction())
    except Exception as error:
        raise DisconnectionError from error


class _Pool(AsyncAdaptedQueuePool):
    def connect(self) -> PoolProxiedConnection:
        try:
            return super().connect()
        except InvalidRequestError as error:
            # PostgreSQL has ended every connection that the pool tried. That is an outage, but
            # SQLAlchemy reports it like a mistake in the program.
            raise ConnectionResetError("PostgreSQL ends all connections") from error


class _MeasuredPool(_Pool):
    """SQLAlchemy has an event for the end of the wait for a connection, but none for its start."""

    forget: Callable[[], None] | None = None

    def connect(self) -> PoolProxiedConnection:
        asked_at = perf_counter()
        try:
            return super().connect()
        finally:
            metrics.observe("flowforge_db_checkout_seconds", perf_counter() - asked_at)

    def dispose(self) -> None:
        if self.forget:
            self.forget()
        super().dispose()

    def numbers(self) -> dict[str, float]:
        return {"used": self.checkedout(), "idle": self.checkedin(), "limit": self.size()}


# SQLAlchemy keeps its loggers at WARNING, but names those of a pool after its class. Below that,
# they repeat the messages of exceptions, which may contain data.
for _pool in (_Pool, _MeasuredPool):
    logging.getLogger(f"{__name__}.{_pool.__name__}").setLevel(logging.WARNING)


class _MeasuredSession(Session):
    """Has the listener below once, which is much cheaper than a listener for each session."""


@event.listens_for(_MeasuredSession, "after_commit")
def _committed(session: Session) -> None:
    if (unit := metrics.current_unit()) and not session.in_nested_transaction():
        unit.commit(session)


def _measure(engine: AsyncEngine) -> None:
    """Only with events of the dialect: one of the engine makes every statement 10 us slower."""
    if isinstance(engine.pool, _MeasuredPool):
        engine.pool.numbers()  # Creates its queue. Otherwise the thread of a scrape could do it.
        engine.pool.forget = metrics.read("flowforge_db_pool_connections", engine.pool.numbers)
    dialect = engine.sync_engine.dialect
    event.listen(engine.sync_engine, "do_execute", _measured(dialect.do_execute))
    event.listen(engine.sync_engine, "do_executemany", _measured(dialect.do_executemany))


def _measured(execute: Callable[..., None]) -> Callable[..., bool]:
    """Execute a statement in place of SQLAlchemy, which True tells it."""

    def measured(cursor: object, statement: str, parameters: object, context: Any) -> bool:
        if not context.root_connection.in_transaction():
            return False  # SQLAlchemy gets to know the server, once and before any transaction.
        metrics.execute_measured(execute, cursor, statement, parameters, context)
        return True

    return measured


async def ping_database(engine: AsyncEngine) -> None:
    works = False  # Also if it is cancelled: that is how the caller limits the time.
    try:
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))
            works = True
    finally:
        metrics.dependency("postgres", works=works)


@asynccontextmanager
async def transaction(
    engine: AsyncEngine, timeout_seconds: float, operation: str = "request"
) -> AsyncIterator[AsyncSession]:
    """Commit when the block ends, or roll everything back if it raises or takes too long.

    The operation is only for the metrics: one of metric_catalogue.OPERATIONS.
    """
    with metrics.unit_of(operation) as unit:
        kind = _MeasuredSession if unit else Session
        limit = asyncio.timeout(timeout_seconds)
        try:
            async with (
                limit,
                AsyncSession(engine, sync_session_class=kind, expire_on_commit=False) as session,
                session.begin(),
            ):
                yield session
        except Exception as error:
            # If the time ended before any statement, all connections were in use here. Those who
            # have them know whether PostgreSQL answers.
            if unit and (unit.began_at is not None or not limit.expired()):
                _notice(unit, error)
            if limit.expired():
                _report_exhaustion(engine)
            raise
        if unit:
            _notice(unit)


def log_when_committed(session: AsyncSession, message: str, **about: object) -> None:
    """Never for something that was rolled back, and never with the contents of a run."""
    event.listen(
        session.sync_session,
        "after_commit",
        lambda _: logger.info(message, extra=about),
        once=True,
    )


_exhaustion_reported: dict[str, float] = {}


def _report_exhaustion(engine: AsyncEngine) -> None:
    """A transaction took too long, and others have all the connections. Say it once a minute."""
    pool = engine.pool
    if not isinstance(pool, AsyncAdaptedQueuePool) or pool.checkedout() < pool.size():
        return
    name = str(id(engine))
    if monotonic() - _exhaustion_reported.get(name, -math.inf) >= 60:  # noqa: PLR2004 - seconds
        _exhaustion_reported[name] = monotonic()
        about = {"event": "pool_exhausted", "used": pool.checkedout(), "limit": pool.size()}
        logger.warning("All connections to PostgreSQL are in use", extra=about)


def _notice(unit: metrics.Unit, error: Exception | None = None) -> None:
    """Whether PostgreSQL answered. An error of the caller before any statement says nothing."""
    # 57014: PostgreSQL itself has ended a statement, such as a slow one of the snapshot.
    answered = getattr(getattr(error, "orig", None), "sqlstate", None) == "57014"
    if error and not unit.committed and not answered and is_unavailable(error):
        metrics.dependency("postgres", works=False)
    elif unit.began_at is not None:
        metrics.dependency("postgres", works=True)


class OwnConnection:
    """One connection without a pool, for a lock that belongs to it. Every problem is an OSError."""

    def __init__(self, connection: Any) -> None:
        self._connection = connection

    @classmethod
    async def open(cls, settings: Settings, **server_settings: str) -> Self:
        with _noticed(), _as_os_error():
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
        with _noticed(), _as_os_error():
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
def _noticed() -> Iterator[None]:
    """A standby uses PostgreSQL in no other way. Without this, it would show an old outage."""
    try:
        yield
    except OSError:
        metrics.dependency("postgres", works=False)
        raise
    metrics.dependency("postgres", works=True)


@contextmanager
def _as_os_error() -> Iterator[None]:
    try:
        yield
    except (
        asyncpg.PostgresError,
        asyncpg.InterfaceError,
        asyncpg.InternalClientError,  # PostgreSQL has ended it, and the driver has just heard so.
    ) as error:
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
