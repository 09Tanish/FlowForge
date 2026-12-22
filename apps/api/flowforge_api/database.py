"""One transaction for each request that needs PostgreSQL."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import Request
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from flowforge_api.errors import ApiError
from flowforge_shared import database

logger = logging.getLogger(__name__)


@asynccontextmanager
async def transaction(request: Request) -> AsyncIterator[AsyncSession]:
    """Commit when the block ends, or roll everything back if it raises.

    A handler builds its response after the block, so that nobody is told about unsaved changes.
    """
    state = request.app.state
    try:
        limit = state.settings.database_timeout_seconds
        async with database.transaction(state.engine, limit) as session:
            yield session
    except (OSError, DBAPIError) as error:
        if not database.is_unavailable(error):
            raise
        logger.exception("PostgreSQL did not answer")
        message = "The database is unavailable. It isn't certain whether a change was saved."
        raise ApiError(503, "database_unavailable", message) from None
