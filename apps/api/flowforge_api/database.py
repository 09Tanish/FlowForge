"""One transaction for each request that needs PostgreSQL."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID

from fastapi import Request
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from flowforge_api.errors import ApiError
from flowforge_shared import database
from flowforge_shared.logging import request_id_var
from flowforge_shared.tables import AuditEntry

logger = logging.getLogger(__name__)


@asynccontextmanager
async def transaction(request: Request) -> AsyncIterator[AsyncSession]:
    """Commit when the block ends, or roll everything back if it raises.

    What somebody changed is noted in the audit log. A handler builds its response after the block,
    so that nobody is told about unsaved changes.
    """
    state = request.app.state
    try:
        limit = state.settings.database_timeout_seconds
        async with database.transaction(state.engine, limit) as session:
            yield session
            # Together with the change, so that neither exists without the other.
            if getattr(request.state, "actor", None) and _changes_something(request):
                await audited(session, request)
    except (OSError, DBAPIError) as error:
        if not database.is_unavailable(error):
            raise
        logger.exception("PostgreSQL did not answer")
        message = "The database is unavailable. It isn't certain whether a change was saved."
        raise ApiError(503, "database_unavailable", message) from None


def _changes_something(request: Request) -> bool:
    if request.method in ("GET", "HEAD") or getattr(request.state, "is_audited", False):
        return False
    # A handler that only checks something. It has the role that only reads.
    return not getattr(request.state, "saves_nothing", False)


async def audited(
    session: AsyncSession,
    request: Request,
    *,
    target: UUID | None = None,
    user_id: UUID | None = None,
) -> None:
    """Note this request. A handler says what it created with `request.state.target`."""
    actor = getattr(request.state, "actor", None)
    # The most specific part of the path, such as the run in /runs/{run_id}/cancel.
    in_path = next(reversed(request.path_params.values()), None)
    found = target or getattr(request.state, "target", None) or in_path
    session.add(
        AuditEntry(
            user_id=user_id or (actor.id if actor else None),
            action=request.scope["route"].name,
            target_id=None if found is None else str(found),
            about=getattr(request.state, "about", None),
            request_id=request_id_var.get(),
        )
    )
    await session.flush()
    request.state.is_audited = True
