"""F-17 with a real Redis: every command ends in time, and the client recovers by itself."""

import asyncio
import re
import time
from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from conftest import ROOT
from outages import IMAGE, Gate, OwnRedis
from redis.exceptions import AuthenticationError
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import TimeoutError as RedisTimeoutError

from flowforge_engine.config import EngineSettings
from flowforge_shared.redis import create_redis, is_redis_unavailable, ping_redis

LIMIT = 0.5  # As in gated_settings.


@contextmanager
def within(seconds: float) -> Iterator[None]:
    started = time.monotonic()
    yield
    assert time.monotonic() - started < seconds + 0.3


def test_the_disposable_redis_is_the_pinned_one() -> None:
    compose = (ROOT / "docker-compose.yml").read_text()
    assert re.findall(r"image: (redis:.*)", compose) == [IMAGE]


async def test_redis_is_away_and_comes_back(
    gated_settings: EngineSettings, own_redis: OwnRedis
) -> None:
    """The same client continues. Its old connections are dead, and that must not show."""
    async with create_redis(gated_settings) as redis:
        await asyncio.gather(*(ping_redis(redis) for _ in range(5)))
        await asyncio.to_thread(own_redis.stop)
        for _ in range(20):  # More often than there are connections in the pool.
            with within(LIMIT), pytest.raises((RedisConnectionError, RedisTimeoutError)):
                await ping_redis(redis)
        await asyncio.to_thread(own_redis.start)
        await asyncio.sleep(0.3)
        await asyncio.gather(*(ping_redis(redis) for _ in range(5)))


async def test_redis_freezes(gated_settings: EngineSettings, redis_gate: Gate) -> None:
    async with create_redis(gated_settings) as redis:
        await ping_redis(redis)
        redis_gate.freeze()
        for _ in range(3):
            with within(LIMIT), pytest.raises(RedisTimeoutError):
                await ping_redis(redis)
        assert redis_gate.connections <= 4  # One for each attempt, and not eleven.
        redis_gate.open()
        await ping_redis(redis)


async def test_redis_stops_during_a_command(
    gated_settings: EngineSettings, redis_gate: Gate
) -> None:
    async with create_redis(gated_settings, blocking_seconds=5) as redis:
        waiting = asyncio.create_task(redis.execute_command("BLPOP", "nothing", 5))
        await asyncio.sleep(0.2)
        redis_gate.close()
        with within(0.2), pytest.raises(RedisConnectionError):
            await waiting
        redis_gate.open()
        await ping_redis(redis)


async def test_a_wrong_password_is_reported_at_once(
    gated_settings: EngineSettings, redis_gate: Gate
) -> None:
    wrong = gated_settings.model_copy(
        update={"redis_password": type(gated_settings.redis_password)("wrong")}
    )
    async with create_redis(wrong) as redis:
        with within(0.1), pytest.raises(AuthenticationError) as raised:
            await ping_redis(redis)
    assert is_redis_unavailable(raised.value)
    assert redis_gate.connections == 1


async def test_a_blocking_read(
    gated_settings: EngineSettings, own_redis: OwnRedis, redis_gate: Gate
) -> None:
    """It waits as long as it was told to. A frozen server is noticed one limit later."""
    await own_redis.client.xgroup_create("s", "g", id="0", mkstream=True)

    async def read() -> object:
        return await redis.xreadgroup("g", "c", {"s": ">"}, block=1000)

    async with create_redis(gated_settings, blocking_seconds=1, max_connections=1) as redis:
        started = time.monotonic()
        assert not await read()
        assert time.monotonic() - started >= 1
        reading = asyncio.create_task(read())
        await asyncio.sleep(0.1)
        redis_gate.freeze()
        with within(1 + LIMIT), pytest.raises(RedisTimeoutError):
            await reading
        redis_gate.open()

        # Interrupted by the caller. The only connection is free again afterwards.
        reading = asyncio.create_task(read())
        await asyncio.sleep(0.1)
        reading.cancel()
        with within(0.1), pytest.raises(asyncio.CancelledError):
            await reading
        await ping_redis(redis)


async def test_closing_during_a_command(gated_settings: EngineSettings, redis_gate: Gate) -> None:
    redis = create_redis(gated_settings)
    await ping_redis(redis)
    redis_gate.freeze()
    asking = asyncio.create_task(ping_redis(redis))
    await asyncio.sleep(0.1)
    with within(LIMIT):
        await redis.aclose()
        assert is_redis_unavailable((await asyncio.gather(asking, return_exceptions=True))[0])  # type: ignore[arg-type]
