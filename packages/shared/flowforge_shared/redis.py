"""Redis connectivity. Every command ends within a stated time, and none is repeated in secret."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from pydantic import Field
from redis.asyncio import BlockingConnectionPool, Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import ResponseError
from redis.exceptions import TimeoutError as RedisTimeoutError

from flowforge_shared import metrics
from flowforge_shared.config import Password, Port, Settings


class RedisSettings(Settings):
    """For the processes that use Redis. Migrations, for example, don't."""

    redis_host: str = Field(min_length=1)
    redis_port: Port = 6379
    redis_password: Password


class BoundedRedis(Redis):
    """Limits a whole command: waiting for a connection, connecting, signing in and the answer.

    The timeouts of the library count for each of these parts again. A pipeline doesn't come
    through here, so it needs `bounded` around it.
    """

    def __init__(self, pool: BlockingConnectionPool, limit_seconds: float) -> None:
        super().__init__(connection_pool=pool)
        self.auto_close_connection_pool = True
        self.limit_seconds = limit_seconds

    async def execute_command(self, *args: Any, **options: Any) -> Any:
        async with bounded(self.limit_seconds):
            return await super().execute_command(*args, **options)  # type: ignore[no-untyped-call]


@asynccontextmanager
async def bounded(seconds: float) -> AsyncIterator[None]:
    """Limit whatever is done with Redis, and note whether Redis answered."""
    try:
        async with asyncio.timeout(seconds):
            yield
    except TimeoutError as error:
        metrics.dependency("redis", works=False)
        raise RedisTimeoutError("Redis took too long") from error
    except (RedisConnectionError, RedisTimeoutError):
        metrics.dependency("redis", works=False)
        raise
    except ResponseError:  # An answer too. Other errors, or being cancelled, say nothing.
        metrics.dependency("redis", works=True)
        raise
    metrics.dependency("redis", works=True)


def create_redis(
    settings: RedisSettings, *, blocking_seconds: float = 0, max_connections: int = 10
) -> BoundedRedis:
    """Create a client. It connects on first use, so a process can start before Redis.

    A command that waits on the server, such as XREADGROUP with BLOCK, needs a client of its own
    with that time as `blocking_seconds`. The others would otherwise have to be as patient.
    """
    limit = settings.dependency_timeout_seconds + blocking_seconds
    pool = BlockingConnectionPool(
        max_connections=max_connections,
        timeout=limit,
        host=settings.redis_host,
        port=settings.redis_port,
        password=settings.redis_password.get_secret_value(),
        socket_connect_timeout=settings.dependency_timeout_seconds,
        socket_timeout=limit,
        # The default is ten, each with the full timeout. Whether something may be repeated is for
        # the caller to decide: without an answer, a message may have been added or not.
        retry=Retry(NoBackoff(), 0),
        decode_responses=True,
        # Bytes that aren't text must not make everything that was read with them unusable.
        encoding_errors="replace",
    )
    return BoundedRedis(pool, limit)


async def ping_redis(client: Redis) -> None:
    await client.ping()


def is_redis_unavailable(error: BaseException) -> bool:
    """Whether Redis didn't answer or didn't let us in, as opposed to refusing a command."""
    return isinstance(error, RedisConnectionError | RedisTimeoutError)
