"""Deletes or empties runs that have ended: docs/architecture/retention.md

Runs that continue each other belong together, because the later ones have a copy of the input and
use the results of the earlier ones. So a chain is always treated as a whole.
"""

from datetime import timedelta
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

_CHAIN = """
    FROM runs WHERE id = (SELECT coalesce(origin_run_id, id) FROM runs WHERE id = :run_id)
        OR origin_run_id = (SELECT coalesce(origin_run_id, id) FROM runs WHERE id = :run_id)
"""
_LOCK = text(f"SELECT id, finished_at {_CHAIN} FOR UPDATE SKIP LOCKED")
_COUNT = text(f"SELECT count(*) {_CHAIN}")
# Asked with the locks, because a review may have been changed until then.
_IS_NEEDED = text("""
    SELECT max(finished_at) >= now() - CAST(:keep AS interval) OR bool_or(
        state = 'failed' AND (
            coalesce(status NOT IN ('resolved', 'ignored'), true)
            OR updated_at >= now() - CAST(:keep AS interval)
        )
    )
    FROM runs LEFT JOIN run_reviews ON run_id = id WHERE id = ANY(:ids)
""")
# In this order nothing is looked up row by row. Reviews and occurrences go with their runs.
_DELETE = tuple(
    text(f"DELETE FROM {table} WHERE {key} = ANY(:ids)")  # noqa: S608 - only constants
    for table, key in (
        ("run_events", "run_id"),
        ("step_outputs", "run_id"),
        ("step_attempts", "run_id"),
        ("steps", "run_id"),
        ("runs", "id"),
    )
)
# The ports stay, because they say which way the run took.
_EMPTY_OUTPUTS = text("UPDATE step_outputs SET data = 'null' WHERE run_id = ANY(:ids)")
_EMPTY_RUNS = text("""
    UPDATE runs SET input = '{}', emptied_at = now() WHERE id = ANY(:ids) AND emptied_at IS NULL
""")


class ChainInUseError(Exception):
    """Somebody else is using one of the runs at this moment."""


class ChainNotEndedError(Exception):
    """One of the runs hasn't ended."""


async def _lock_chain(session: AsyncSession, run_id: UUID) -> list[UUID]:
    """Lock all runs that continue each other with this one. Nobody waits for a lock here.

    With the last one locked, no further run can continue it. So the number is final.
    """
    locked = (await session.execute(_LOCK, {"run_id": run_id})).all()
    if len(locked) != await session.scalar(_COUNT, {"run_id": run_id}):
        raise ChainInUseError
    if any(run.finished_at is None for run in locked):
        raise ChainNotEndedError
    return [run.id for run in locked]


async def delete_chain(session: AsyncSession, run_id: UUID, keep: timedelta) -> int:
    """Delete a run and those that continue each other with it. 0: one of them is still needed."""
    try:
        ids = await _lock_chain(session, run_id)
    except (ChainInUseError, ChainNotEndedError):
        return 0
    if not ids or await session.scalar(_IS_NEEDED, {"ids": ids, "keep": keep}):
        return 0
    for statement in _DELETE:
        await session.execute(statement, {"ids": ids})
    return len(ids)


async def empty_chain(session: AsyncSession, run_id: UUID) -> list[UUID]:
    """Remove the inputs and outputs of a run and of those that continue each other with it.

    Returns them, or nothing if there is no such run. States, times and events stay.
    """
    ids = await _lock_chain(session, run_id)
    if ids:
        await session.execute(_EMPTY_OUTPUTS, {"ids": ids})
        await session.execute(_EMPTY_RUNS, {"ids": ids})
    return ids
