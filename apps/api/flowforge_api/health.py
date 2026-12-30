"""Liveness and readiness endpoints."""

import asyncio
import logging
from collections.abc import Awaitable
from typing import Literal

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel

from flowforge_shared.database import ping_database
from flowforge_shared.redis import ping_redis

logger = logging.getLogger(__name__)
router = APIRouter(tags=["health"])

CheckStatus = Literal["ok", "unavailable"]


class HealthResponse(BaseModel):
    status: Literal["ok"]
    version: str


class ReadinessChecks(BaseModel):
    postgres: CheckStatus
    redis: CheckStatus


class ReadinessResponse(BaseModel):
    status: Literal["ready", "not_ready"]
    checks: ReadinessChecks


async def _check(name: str, ping: Awaitable[None], timeout_seconds: float) -> CheckStatus:
    """Answer in time. Dropping a connection that hangs takes the driver as long once more."""
    task = asyncio.ensure_future(ping)
    try:
        done, _ = await asyncio.wait([task], timeout=timeout_seconds)
    finally:
        task.cancel()
    if done and not task.cancelled() and task.exception() is None:
        return "ok"
    error = task.exception() if done and not task.cancelled() else TimeoutError()
    task.add_done_callback(lambda late: late.cancelled() or late.exception())  # Nobody asks again.
    # Any failure means unavailable. The type is enough to diagnose; messages may hold secrets.
    logger.warning(
        "Dependency check failed",
        extra={"dependency": name, "error_type": type(error).__name__},
    )
    return "unavailable"


@router.get("/health", summary="Is the API process alive?")
async def health(request: Request) -> HealthResponse:
    return HealthResponse(status="ok", version=request.app.version)


@router.get(
    "/ready",
    summary="Can the API reach PostgreSQL and Redis?",
    responses={503: {"model": ReadinessResponse, "description": "A dependency is unavailable"}},
)
async def ready(request: Request, response: Response) -> ReadinessResponse:
    state = request.app.state
    limit = state.settings.dependency_timeout_seconds
    postgres, redis = await asyncio.gather(
        _check("postgres", ping_database(state.engine), limit),
        _check("redis", ping_redis(state.redis), limit),
    )
    is_ready = postgres == redis == "ok"
    if not is_ready:
        response.status_code = 503
    return ReadinessResponse(
        status="ready" if is_ready else "not_ready",
        checks=ReadinessChecks(postgres=postgres, redis=redis),
    )
