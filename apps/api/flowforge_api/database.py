"""One transaction for each request that needs PostgreSQL."""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import Request
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from flowforge_api.errors import ApiError

logger = logging.getLogger(__name__)


def _is_connection_problem(error: DBAPIError) -> bool:
    # Classes of PostgreSQL's error codes: connection, too few resources, server shutting down.
    code = getattr(error.orig, "sqlstate", None) or ""
    return error.connection_invalidated or code[:2] in ("08", "53", "57")


@asynccontextmanager
async def transaction(request: Request) -> AsyncIterator[AsyncSession]:
    """Commit when the block ends, or roll everything back if it raises.

    A handler builds its response after the block, so that nobody is told about unsaved changes.
    """
    state = request.app.state
    try:
        async with (
            asyncio.timeout(state.settings.database_timeout_seconds),
            AsyncSession(state.engine, expire_on_commit=False) as session,
            session.begin(),
        ):
            yield session
    except (OSError, DBAPIError) as error:  # TimeoutError is an OSError.
        if isinstance(error, DBAPIError) and not _is_connection_problem(error):
            raise
        logger.exception("PostgreSQL did not answer")
        message = "The database is unavailable. It isn't certain whether a change was saved."
        raise ApiError(503, "database_unavailable", message) from None
