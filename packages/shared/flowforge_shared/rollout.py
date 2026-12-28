"""Whether this installation may create runs that older processes couldn't execute.

The API and the scheduler ask the same: docs/architecture/phase-2c-readiness.md#updating
Each function returns None, or the code and message of the refusal.
"""

from typing import Any

from sqlalchemy import ColumnElement, all_, func, literal, select
from sqlalchemy.ext.asyncio import AsyncSession

from flowforge_core.definition import is_format_2
from flowforge_shared.tables import Worker, WorkerState


async def format_refusal(
    session: AsyncSession, document: dict[str, Any], *, enabled: bool
) -> tuple[str, str] | None:
    """For what uses retries, which every process has to be able to execute."""
    if not is_format_2(document):
        return None
    unable = literal(document["schema_version"]) != all_(Worker.schema_versions)
    return await switch_refusal(
        session, unable, "Workflows in format 2", "read format 2", enabled=enabled
    )


async def switch_refusal(
    session: AsyncSession, unable: ColumnElement[bool], what: str, does: str, *, enabled: bool
) -> tuple[str, str] | None:
    if not enabled:
        return "retries_not_enabled", f"{what} are switched off in this installation."
    # What counts is the last report, as in GET /operations. Without any worker, none is too old.
    outdated = select(func.count()).where(
        Worker.state != WorkerState.OFFLINE, Worker.expires_at >= func.now(), unable
    )
    if number := await session.scalar(outdated):
        return "workers_outdated", f"{number} of the workers can't {does} yet. Update them first."
    return None
