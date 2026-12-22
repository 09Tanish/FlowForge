"""Redis connectivity."""

from redis.asyncio import Redis

from flowforge_api.config import ApiSettings


def create_redis(settings: ApiSettings) -> Redis:
    """Create a client. It connects on first use, so the API can start before Redis."""
    return Redis(
        host=settings.redis_host,
        port=settings.redis_port,
        password=settings.redis_password.get_secret_value(),
        socket_connect_timeout=settings.dependency_timeout_seconds,
        socket_timeout=settings.dependency_timeout_seconds,
        decode_responses=True,
    )


async def ping_redis(client: Redis) -> None:
    await client.ping()
