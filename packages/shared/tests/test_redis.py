"""F-17: whatever Redis does, a command ends within the limit and is sent at most once."""

import asyncio
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import contextmanager

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import ResponseError
from redis.exceptions import TimeoutError as RedisTimeoutError

from flowforge_shared import metrics
from flowforge_shared.redis import (
    BoundedRedis,
    RedisSettings,
    bounded,
    create_redis,
    is_redis_unavailable,
    ping_redis,
)

LIMIT = 0.4
TOLERANCE = 0.3  # For a busy computer.


class Server:
    """Accepts connections, notes what it receives, and answers as the test wants."""

    def __init__(self) -> None:
        self.port = 0
        self.connections = 0
        self.received = b""
        # None as an answer ends the connection.
        self.answer: Callable[[bytes], Awaitable[bytes | None]] | None = None

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.connections += 1
        while data := await reader.read(4096):
            self.received += data
            if self.answer:
                if (answer := await self.answer(data)) is None:
                    break
                writer.write(answer)
        writer.close()


def answer_politely(data: bytes) -> bytes:
    """What Redis says to the commands of a new connection, and "OK" to everything else."""
    return b"%1\r\n+proto\r\n:3\r\n" if b"HELLO" in data else b"+OK\r\n" * data.count(b"*")


@pytest.fixture
async def server() -> AsyncIterator[Server]:
    created = Server()
    listening = await asyncio.start_server(created.handle, "127.0.0.1", 0)
    created.port = listening.sockets[0].getsockname()[1]
    yield created
    listening.close()


def client(port: int, *, blocking_seconds: float = 0, max_connections: int = 10) -> BoundedRedis:
    settings = RedisSettings(
        postgres_host="unused",
        postgres_user="unused",
        postgres_password="unused",
        postgres_db="unused",
        redis_host="127.0.0.1",
        redis_port=port,
        redis_password="unit-test-s3cret",
        dependency_timeout_seconds=LIMIT,
    )
    return create_redis(
        settings, blocking_seconds=blocking_seconds, max_connections=max_connections
    )


@contextmanager
def takes(at_least: float, at_most: float) -> Iterator[None]:
    started = time.monotonic()
    yield
    assert at_least <= time.monotonic() - started <= at_most + TOLERANCE


async def test_a_closed_port_fails_at_once() -> None:
    async with client(1) as redis:
        with takes(0, 0.1), pytest.raises(RedisConnectionError) as raised:
            await ping_redis(redis)
    assert is_redis_unavailable(raised.value)


async def test_a_silent_server_costs_one_limit_and_one_connection(server: Server) -> None:
    async with client(server.port) as redis:
        with takes(LIMIT * 0.9, LIMIT), pytest.raises(RedisTimeoutError) as raised:
            await ping_redis(redis)
    assert server.connections == 1
    assert is_redis_unavailable(raised.value)


async def test_the_limit_covers_all_parts_of_a_command_together(server: Server) -> None:
    """Signing in needs several answers. Each one alone is within the limit."""

    async def slowly(data: bytes) -> bytes:
        await asyncio.sleep(LIMIT * 0.7)
        return answer_politely(data)

    server.answer = slowly
    async with client(server.port) as redis:
        with takes(LIMIT * 0.9, LIMIT), pytest.raises(RedisTimeoutError):
            await redis.set("key", "value")


async def test_a_write_without_an_answer_is_not_repeated(server: Server) -> None:
    """Nobody knows whether it happened. Repeating it in secret could add something twice."""

    async def lose_the_answer(data: bytes) -> bytes:
        return b"" if b"XADD" in data else answer_politely(data)

    server.answer = lose_the_answer
    async with client(server.port) as redis:
        with pytest.raises(RedisTimeoutError):
            await redis.xadd("stream", {"a": "1"})
        assert server.received.count(b"XADD") == 1
        async with redis.pipeline(False) as pipeline:
            pipeline.xadd("stream", {"a": "2"})
            with takes(LIMIT * 0.9, LIMIT), pytest.raises(RedisTimeoutError):
                async with bounded(redis.limit_seconds):
                    await pipeline.execute()
    assert server.received.count(b"XADD") == 2


async def test_a_write_is_not_repeated_after_the_connection_ended(server: Server) -> None:
    async def hang_up(data: bytes) -> bytes | None:
        return None if b"XADD" in data else answer_politely(data)

    server.answer = hang_up
    async with client(server.port) as redis:
        with pytest.raises(RedisConnectionError):
            await redis.xadd("stream", {"a": "1"})
    assert server.received.count(b"XADD") == 1


async def test_only_the_blocking_client_is_patient(server: Server) -> None:
    async with client(server.port, blocking_seconds=0.5) as patient:
        with takes(0.8, 0.5 + LIMIT), pytest.raises(RedisTimeoutError):
            await patient.xreadgroup("group", "consumer", {"stream": ">"}, block=500)


async def test_failed_and_cancelled_commands_give_their_connection_back(server: Server) -> None:
    async with client(server.port, max_connections=2) as redis:
        for _ in range(3):
            cancelled = [asyncio.create_task(ping_redis(redis)) for _ in range(6)]
            await asyncio.sleep(0.05)
            for task in cancelled:
                task.cancel()
            results = await asyncio.gather(*cancelled, return_exceptions=True)
            assert {type(result) for result in results} == {asyncio.CancelledError}

        async def answer(data: bytes) -> bytes:
            return answer_politely(data)

        server.answer = answer
        await asyncio.gather(*(ping_redis(redis) for _ in range(20)))


async def test_waiting_for_a_connection_is_limited_too(server: Server) -> None:
    async with client(server.port, max_connections=1) as redis:
        with takes(LIMIT * 0.9, LIMIT):
            results = await asyncio.gather(
                *(ping_redis(redis) for _ in range(5)), return_exceptions=True
            )
    assert all(isinstance(result, Exception) and is_redis_unavailable(result) for result in results)
    assert server.connections <= 2


def test_a_refused_command_is_not_an_outage() -> None:
    assert not is_redis_unavailable(ResponseError("WRONGTYPE"))
    assert not is_redis_unavailable(TimeoutError())  # That of PostgreSQL.


async def test_every_use_says_whether_redis_answered(
    server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    said: list[bool] = []
    monkeypatch.setattr(metrics, "dependency", lambda _, *, works: said.append(works))

    async def refuse(data: bytes) -> bytes:
        return b"-ERR no\r\n" if b"$3\r\nSET\r\n" in data else answer_politely(data)

    server.answer = refuse
    async with client(server.port) as redis:
        await ping_redis(redis)
        with pytest.raises(ResponseError):
            await redis.set("key", "value")
        async with bounded(LIMIT), redis.pipeline(False) as pipeline:
            pipeline.set("other", "value")
            await pipeline.execute(raise_on_error=False)
        assert said == [True, True, True], "a refusal is an answer"
        server.answer = None
        cancelled = asyncio.create_task(ping_redis(redis))
        await asyncio.sleep(0.05)
        cancelled.cancel()
        await asyncio.gather(cancelled, return_exceptions=True)
        assert len(said) == 3, "who gives up doesn't know"
        with pytest.raises(RedisTimeoutError):
            await ping_redis(redis)
    async with client(1) as redis:
        with pytest.raises(RedisConnectionError):
            await ping_redis(redis)
    assert said[3:] == [False, False]
