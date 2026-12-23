"""Sending uses a pipeline, which the limits of the client don't cover by themselves."""

import asyncio
import time
from uuid import UUID, uuid4

import pytest
from redis.exceptions import TimeoutError as RedisTimeoutError

from flowforge_engine.config import EngineSettings
from flowforge_engine.messages import StepMessage
from flowforge_engine.stream import TaskStream

LIMIT = 0.4


async def test_sending_a_batch_has_one_limit_for_everything() -> None:
    """Each answer of this server comes in time, but signing in and sending need several."""

    async def slowly(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        while data := await reader.read(4096):
            await asyncio.sleep(LIMIT * 0.7)
            hello = b"%1\r\n+proto\r\n:3\r\n"
            writer.write(hello if b"HELLO" in data else b"+OK\r\n" * data.count(b"*"))
        writer.close()

    server = await asyncio.start_server(slowly, "127.0.0.1", 0)
    settings = EngineSettings(
        postgres_host="unused",
        postgres_user="unused",
        postgres_password="unused",
        postgres_db="unused",
        redis_host="127.0.0.1",
        redis_port=server.sockets[0].getsockname()[1],
        redis_password="unit-test-s3cret",
        dependency_timeout_seconds=LIMIT,
    )
    stream = TaskStream(settings, uuid4())
    message = StepMessage(run_id=UUID(int=1), node_id="start", attempt=1)
    started = time.monotonic()
    with pytest.raises(RedisTimeoutError):
        await stream.submit([message, message])
    assert time.monotonic() - started < LIMIT + 0.2
    await stream.close()
    server.close()
