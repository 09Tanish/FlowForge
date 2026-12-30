"""Tells people which workers there are: docs/architecture/worker-registry.md

A report never decides about a step, and a step is never taken from a worker because its reports
stopped. Only leases do that. If the registry can't be written, the worker works on.
"""

import asyncio
import logging
from collections.abc import Callable
from datetime import timedelta
from importlib.metadata import version
from time import monotonic
from uuid import UUID

from sqlalchemy import delete, extract, func, literal, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from flowforge_core.definition import SCHEMA_VERSIONS
from flowforge_engine.handlers import Handlers
from flowforge_engine.monitoring import Happened
from flowforge_engine.storage import Storage
from flowforge_shared.database import is_unavailable
from flowforge_shared.runs import lease_end
from flowforge_shared.tables import Worker, WorkerEnd, WorkerState

logger = logging.getLogger(__name__)

# After this many intervals without a report, a worker counts as offline.
MISSED_REPORTS = 3
KEEP = timedelta(days=1)  # How long a worker that is gone remains visible.


class Registration:
    """What one worker reports about itself."""

    def __init__(
        self,
        storage: Storage,
        owner: UUID,
        handlers: Handlers,
        busy: Callable[[], int],
        ready: asyncio.Event,
    ) -> None:
        self._storage = storage
        self._owner = owner
        self._node_types = sorted(_name(kind) for kind in handlers)
        self._busy = busy
        self._ready = ready  # Set once the worker can read from the queue.
        self._started = monotonic()
        self._state = WorkerState.STARTING
        self._changed = asyncio.Event()
        self._is_known = False

    async def report_regularly(self) -> None:
        failed = False
        while True:
            self._changed.clear()
            if self._state is WorkerState.STARTING and self._ready.is_set():
                self._state = WorkerState.HEALTHY
            try:
                await self.report()
            except Exception as error:
                if not failed:  # Not again for every report while PostgreSQL is down.
                    why = "did not answer" if is_unavailable(error) else "refused it"
                    logger.warning(f"Worker could not report: PostgreSQL {why}", exc_info=error)
                failed = True
            else:
                failed = False
                if self._state is WorkerState.HEALTHY and not self._is_known:
                    self._is_known = True
                    settings = self._storage.settings
                    about = {"worker": self._owner, "worker_name": settings.engine_worker_name}
                    about |= {"event": "worker_registered", "places": settings.engine_concurrency}
                    logger.info("Worker registered", extra=about)
            await self._pause()

    async def _pause(self) -> None:
        waiting = [asyncio.create_task(self._changed.wait())]
        if self._state is WorkerState.STARTING:
            waiting.append(asyncio.create_task(self._ready.wait()))
        try:
            await asyncio.wait(
                waiting,
                timeout=self._storage.settings.engine_heartbeat_seconds,
                return_when=asyncio.FIRST_COMPLETED,
            )
        finally:
            for task in waiting:
                task.cancel()

    def drain(self) -> None:
        self._state = WorkerState.DRAINING
        self._changed.set()

    async def say_goodbye(self) -> None:
        self._state = WorkerState.OFFLINE
        await self.report()

    async def report(self) -> None:
        settings = self._storage.settings
        now = func.clock_timestamp()
        lasting = {
            "name": settings.engine_worker_name,
            "version": version("flowforge-engine"),
            "node_types": self._node_types,
            "schema_versions": list(SCHEMA_VERSIONS),
            "recovers_runs": True,
            "capacity": settings.engine_concurrency,
            "started_at": now - timedelta(seconds=monotonic() - self._started),
        }
        current = {
            "state": self._state,
            "ended": WorkerEnd.STOPPED if self._state is WorkerState.OFFLINE else None,
            "busy": self._busy(),
            "counts": self._storage.monitor.summary(),
            "heartbeat_at": now,
            "expires_at": lease_end(MISSED_REPORTS * settings.engine_heartbeat_seconds),
        }
        async with self._storage.transaction("report") as session:
            await session.execute(
                insert(Worker)
                .values(id=self._owner, **lasting, **current)
                # A late report can't bring back a worker that has said goodbye.
                .on_conflict_do_update(
                    index_elements=[Worker.id],
                    set_=current,
                    where=or_(Worker.ended.is_(None), Worker.ended != WorkerEnd.STOPPED),
                )
            )


async def is_known(session: AsyncSession, kind: tuple[str, int]) -> bool:
    """Whether some worker had a handler for this type of node lately, even if it is gone now."""
    can = select(Worker.id).where(literal(_name(kind)) == func.any(Worker.node_types))
    return await session.scalar(can.limit(1)) is not None


# Every process may open all of its connections at once: docs/architecture/capacity-planning.md
# Counted are the workers that are here, one API and one orchestrator with their usual settings.
NEEDED = text("""
    SELECT count(*) AS workers, coalesce(sum(capacity + 3), 0) + 15 + 4 AS needed,
        current_setting('max_connections')::integer
            - current_setting('superuser_reserved_connections')::integer AS available
    FROM workers WHERE state <> 'offline'
""")


async def check_connections(storage: Storage, *, was_short: bool) -> bool:
    """Whether PostgreSQL allows fewer connections than all may need. It only warns, and once."""
    async with storage.transaction("report") as session:
        found = (await session.execute(NEEDED)).one()
    is_short = bool(found.needed > found.available)
    if is_short and not was_short:
        about = {"workers": found.workers, "needed": found.needed, "limit": found.available}
        storage.monitor.report(Happened.CONNECTIONS_SHORT, about=about)
    return is_short


async def tidy(storage: Storage) -> None:
    """Mark the workers that disappeared, and forget those that have been gone for long."""
    now = func.clock_timestamp()
    async with storage.transaction("report") as session:
        silent = (
            await session.execute(
                update(Worker)
                .where(Worker.state != WorkerState.OFFLINE, Worker.expires_at < now)
                .values(state=WorkerState.OFFLINE, ended=WorkerEnd.SILENT)
                .returning(Worker.id, Worker.name, extract("epoch", now - Worker.heartbeat_at))
                .execution_options(synchronize_session=False)
            )
        ).all()
        await session.execute(
            delete(Worker)
            .where(Worker.state == WorkerState.OFFLINE, Worker.heartbeat_at < now - KEEP)
            .execution_options(synchronize_session=False)
        )
    for worker, name, seconds in silent:
        about = {"worker": worker, "worker_name": name, "silent_ms": round(seconds * 1000)}
        storage.monitor.report(Happened.WORKER_SILENT, about=about)
        storage.monitor.count("flowforge_worker_ends_total", end="silent")


def _name(kind: tuple[str, int]) -> str:
    return f"{kind[0]}@{kind[1]}"
