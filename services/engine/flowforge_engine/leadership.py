"""Makes sure that one orchestrator is active at a time, with an advisory lock of PostgreSQL.

The lock belongs to a connection. If the process ends, however it ends, the connection closes and
the lock is free. If the process can't be reached any more, PostgreSQL closes the connection after
`engine_leader_seconds` without a sign of life, and before that the process has given up by itself.

Two active orchestrators would only waste work: every change is checked under the lock on its run,
and a second message about a step is refused. docs/architecture/dispatcher-ownership.md explains
this.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from time import monotonic

from flowforge_engine.config import EngineSettings
from flowforge_shared.database import LEADER_LOCK, OwnConnection, is_unavailable

logger = logging.getLogger(__name__)

TRY = "SELECT pg_try_advisory_lock($1)"
# Asks for the lock and not only for an answer: a proxy in between could change the connection.
HELD = """
    SELECT EXISTS (
        SELECT 1 FROM pg_locks WHERE locktype = 'advisory' AND granted AND pid = pg_backend_pid()
        AND (classid::bigint << 32) + objid::bigint = $1 AND objsubid = 1
    )
"""


class Term:
    """The time during which this process is the active one."""

    def __init__(self, asked_at: float, seconds: float) -> None:
        self.over = asyncio.Event()
        self._seconds = seconds
        self.extend(asked_at)

    def extend(self, asked_at: float) -> None:
        """PostgreSQL answered after this moment, so it keeps the lock at least that much longer."""
        self._until = asked_at + self._seconds

    def check(self) -> bool:
        """Whether nobody else can be active. A process that was frozen notices it here."""
        if monotonic() >= self._until:
            self.over.set()
        return not self.over.is_set()

    def is_running(self) -> bool:
        """The same, but it changes nothing, so that another thread may ask."""
        return monotonic() < self._until and not self.over.is_set()


class Leadership:
    def __init__(
        self,
        settings: EngineSettings,
        stopping: asyncio.Event,
        lead: Callable[[Term], Awaitable[None]],
    ) -> None:
        self._settings = settings
        self._interval = settings.engine_leader_seconds / 3
        self._stopping = stopping
        self._lead = lead  # Works until the term is over.
        self._connection: OwnConnection | None = None

    async def work(self) -> bool:
        """Become the active one if there is none, and stay it as long as possible."""
        seconds = self._settings.engine_leader_seconds
        try:
            if self._connection is None:
                self._connection = await OwnConnection.open(
                    self._settings,
                    application_name="flowforge-leadership",
                    idle_session_timeout=str(int(seconds * 1000)),
                )
            asked_at = monotonic()
            if not await self._connection.ask(TRY, LEADER_LOCK, seconds=self._interval):
                return False
            await self._stay(self._connection, Term(asked_at, seconds))
        except BaseException:
            await self.close()
            raise
        await self.close()
        return True

    async def _stay(self, connection: OwnConnection, term: Term) -> None:
        logger.info("Became the active orchestrator", extra={"event": "leader_taken"})
        connection.when_closed(term.over.set)  # At once, unless the network is gone.
        leading = asyncio.ensure_future(self._lead(term))
        events = [asyncio.create_task(event.wait()) for event in (term.over, self._stopping)]
        reason = "stopped"
        try:
            while True:
                done, _ = await asyncio.wait(
                    [leading, *events], timeout=self._interval, return_when=asyncio.FIRST_COMPLETED
                )
                if done:
                    if events[0] in done and not self._stopping.is_set():
                        reason = "connection_lost"
                    break
                asked_at = monotonic()
                if not await connection.ask(HELD, LEADER_LOCK, seconds=self._interval):
                    reason = "lock_lost"
                    break
                term.extend(asked_at)
        except Exception as error:
            if not is_unavailable(error):
                raise
            reason = "connection_lost"
        finally:
            term.over.set()
            for event in events:
                event.cancel()
            # Only then the lock is released, so that nothing overlaps after a normal stop. Every
            # transaction and every command to Redis has a time limit.
            await asyncio.wait([leading])
            about = {"event": "leader_lost", "reason": reason}
            logger.info("No longer the active orchestrator", extra=about)
        await leading

    async def close(self) -> None:
        """Close the connection, which releases the lock."""
        connection, self._connection = self._connection, None
        if connection:
            await connection.close(self._interval)
