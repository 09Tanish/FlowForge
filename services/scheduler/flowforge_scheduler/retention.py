"""Deletes what is older than decision 0018 allows: docs/architecture/retention.md

One small portion in each transaction, and only while no schedule is due. Any number of schedulers
may do it at the same time.
"""

import logging
from collections import Counter
from datetime import UTC, datetime, timedelta
from time import monotonic
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from flowforge_scheduler.config import SchedulerSettings
from flowforge_shared.database import transaction
from flowforge_shared.retention import delete_chain

logger = logging.getLogger(__name__)

# The owner's choice. Another time needs a new decision.
KEEP_RUNS = timedelta(days=90)
KEEP_SESSIONS = timedelta(days=30)
KEEP_AUDIT_LOG = timedelta(days=365)

PAUSE_SECONDS = 3600.0
PORTION = 1000
# For one chain. PostgreSQL looks for the events of each step, which takes about 9 seconds in the
# largest run. Nobody needs the locks meanwhile, but schedules that are due wait for it.
CHAIN_SECONDS = 60.0
_BEGINNING = (datetime(1, 1, 1, tzinfo=UTC), UUID(int=0))

# The last run of each chain, the oldest first. What nobody has reviewed is passed only once.
_NEXT_RUN = text("""
    SELECT finished_at, id FROM runs
    WHERE finished_at < now() - CAST(:keep AS interval)
        AND (finished_at, id) > (CAST(:after AS timestamptz), CAST(:id AS uuid))
        AND NOT EXISTS (SELECT FROM runs later WHERE later.recovers_run_id = runs.id)
        AND (state <> 'failed' OR EXISTS (
            SELECT FROM run_reviews WHERE run_id = id AND status IN ('resolved', 'ignored')
        ))
    ORDER BY finished_at, id LIMIT 1
""")
_ROWS = {
    # Those with a run are deleted with it.
    "schedule_occurrences": ("run_id IS NULL AND created_at", "created_at", KEEP_RUNS),
    "user_sessions": ("least(expires_at, ended_at)", "created_at", KEEP_SESSIONS),
    "audit_log": ("at", "id", KEEP_AUDIT_LOG),
}
_DELETE_ROWS = {
    table: text(f"""
        DELETE FROM {table} WHERE ctid = ANY(ARRAY(
            SELECT ctid FROM {table} WHERE {ended} < now() - CAST(:keep AS interval)
            ORDER BY {order} LIMIT {PORTION} FOR UPDATE SKIP LOCKED
        ))
    """)  # noqa: S608 - only constants of this module
    for table, (ended, order, _) in _ROWS.items()
}


class Retention:
    """Goes through all data once in an hour."""

    def __init__(self) -> None:
        self._next = monotonic()
        self._begin()

    def _begin(self) -> None:
        self._after: tuple[datetime, UUID] | None = _BEGINNING
        self._tables = list(_ROWS)
        self._deleted: Counter[str] = Counter()

    async def delete_some(self, database: AsyncEngine, settings: SchedulerSettings) -> bool:
        """Delete one portion. False: there is nothing to do for a while.

        If that fails, the next call goes on behind it, so that nothing stops all the rest.
        """
        if monotonic() < self._next:
            return False
        if self._after:
            await self._delete_chain(database, self._after)
        elif self._tables:
            table = self._tables.pop()
            values = {"keep": _ROWS[table][2]}
            async with transaction(database, settings.database_timeout_seconds) as session:
                result = await session.execute(_DELETE_ROWS[table], values)
                deleted: int = result.rowcount  # type: ignore[attr-defined]
            self._deleted[table] += deleted
            if deleted == PORTION:
                self._tables.append(table)
        else:
            if found := {table: number for table, number in self._deleted.items() if number}:
                logger.info("Old data deleted", extra={"event": "retention.deleted", **found})
            self._next = monotonic() + PAUSE_SECONDS
            self._begin()
            return False
        return True

    async def _delete_chain(self, database: AsyncEngine, after: tuple[datetime, UUID]) -> None:
        values = {"keep": KEEP_RUNS, "after": after[0], "id": after[1]}
        async with transaction(database, CHAIN_SECONDS) as session:
            found = (await session.execute(_NEXT_RUN, values)).one_or_none()
            self._after = (found.finished_at, found.id) if found else None
            deleted = await delete_chain(session, found.id, KEEP_RUNS) if found else 0
        self._deleted["runs"] += deleted
