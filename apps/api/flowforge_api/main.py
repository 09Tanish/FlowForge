"""Application factory."""

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable
from contextlib import asynccontextmanager
from importlib.metadata import version

from fastapi import APIRouter, Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.routing import APIRoute, iter_route_contexts

from flowforge_api import (
    credentials,
    failures,
    health,
    node_types,
    operations,
    recovery,
    runs,
    schedules,
    sessions,
    timeline,
    users,
    webhooks,
    workflows,
)
from flowforge_api.auth import Limiter, authorize
from flowforge_api.config import ApiSettings
from flowforge_api.errors import ErrorResponse, register_error_handlers
from flowforge_api.middleware import REQUEST_ID_HEADER, RequestContextMiddleware
from flowforge_shared import metrics
from flowforge_shared.config import load_settings
from flowforge_shared.database import create_engine
from flowforge_shared.logging import configure_logging
from flowforge_shared.redis import create_redis
from flowforge_shared.runs import close_database

API_V1_PREFIX = "/api/v1"

logger = logging.getLogger(__name__)


async def _close(name: str, closing: Awaitable[None], timeout_seconds: float) -> None:
    """Close one connection. A dependency that fails or hangs must not block the shutdown."""
    try:
        async with asyncio.timeout(timeout_seconds):
            await closing
    except Exception:
        logger.exception("Connection did not close cleanly", extra={"dependency": name})


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: ApiSettings = app.state.settings
    async with metrics.measuring(settings, "api", app.version, _route_patterns(app)):
        metrics.read("flowforge_http_requests_in_progress", lambda: app.state.requests_in_progress)
        app.state.engine = create_engine(settings, "flowforge-api")
        app.state.redis = create_redis(settings)
        about = {"environment": settings.environment, "version": app.version}
        logger.info("API started", extra=about | {"event": "process_started"})
        try:
            yield
        finally:
            limit = settings.dependency_timeout_seconds
            await asyncio.gather(
                _close("redis", app.state.redis.aclose(), limit),
                _close("postgres", close_database(app.state.engine), limit),
            )
            logger.info("API stopped", extra={"event": "process_stopped"})


def _route_patterns(app: FastAPI) -> set[str]:
    """`/runs/{run_id}`, as the router leaves it in the scope. Pages for developers are `other`."""
    routes = (context.original_route for context in iter_route_contexts(app.routes))
    return {route.path_format for route in routes if isinstance(route, APIRoute)}


def create_app(settings: ApiSettings | None = None) -> FastAPI:
    if settings is None:
        configure_logging()  # So that a configuration error is logged as JSON too.
        settings = load_settings(ApiSettings)
    configure_logging(settings.log_level)

    is_production = settings.environment == "production"
    app = FastAPI(
        title="FlowForge API",
        version=version("flowforge-api"),
        # The description of the API is for developers.
        openapi_url=None if is_production else f"{API_V1_PREFIX}/openapi.json",
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.requests_in_progress = app.state.large_requests = 0
    per_minute = settings.api_requests_per_minute
    app.state.request_limiter = Limiter(per_minute, 60) if per_minute else None
    # Wrong passwords: for one name from one address, and for all names from it.
    app.state.sign_in_limits = {"name": Limiter(10, 900), "address": Limiter(100, 900)}

    # The last middleware added is the outermost, so CORS headers also reach error responses.
    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_credentials=True,  # The cookie of /auth. Only for the origins above.
        allow_headers=[
            "Authorization",
            "Content-Type",
            "Idempotency-Key",
            "If-Match",
            REQUEST_ID_HEADER,
        ],
        expose_headers=["ETag", "Location", "Retry-After", REQUEST_ID_HEADER],
    )
    register_error_handlers(app)

    v1 = APIRouter(
        prefix=API_V1_PREFIX,
        responses={"default": {"model": ErrorResponse}},
        dependencies=[Depends(authorize)],
    )
    v1.include_router(health.router)
    v1.include_router(sessions.router)
    v1.include_router(users.router)
    v1.include_router(workflows.router)
    v1.include_router(node_types.router)
    v1.include_router(runs.router)
    v1.include_router(timeline.router)
    v1.include_router(recovery.router)
    v1.include_router(schedules.router)
    v1.include_router(credentials.router)
    v1.include_router(webhooks.router)
    v1.include_router(failures.router)
    v1.include_router(operations.router)
    app.include_router(v1)
    return app
