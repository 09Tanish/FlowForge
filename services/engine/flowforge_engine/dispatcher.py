"""Sends ready steps to the workers. The only place that does so.

Each pass looks for ready steps in PostgreSQL that were never sent, or too long ago. So there is one
way for new steps, for steps whose message was lost, and for those that an outage held up.
docs/architecture/dispatch-reconciliation.md explains the order of the parts.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from time import monotonic
from typing import Any

from sqlalchemy import text

from flowforge_engine.messages import StepMessage
from flowforge_engine.monitoring import Cause, Happened
from flowforge_engine.storage import Storage
from flowforge_engine.stream import Found, TaskStream

# A message is superseded by then: a step that is still ready was sent again after one interval.
EXPIRY_INTERVALS = 2

# Every step gets a rank: how many steps of its run come before it, counting those that were sent
# and are still waiting. So a run with thousands of ready steps gets no more than its turn. Among
# equals, the run goes first that has waited longest for a claim.
# Only as many runs are looked at as can be needed. :places runs at most have something waiting
# already, so that among the first :places + :batch there are enough others.
# The age is only measured. clock_timestamp() would add a step to the plan, and extract() would take
# milliseconds, as this is calculated for each step before the best are chosen.
SEARCH = """
    WITH sent AS (
        SELECT run_id, count(*) AS steps FROM steps
        WHERE state = 'ready' AND dispatched_at >= now() - make_interval(secs => :interval)
        GROUP BY run_id
    ),
    room AS (
        SELECT greatest(0, least(:batch, :places - coalesce(sum(steps), 0))) AS steps FROM sent
    ),
    candidates AS ({candidates})
    SELECT candidates.id, step.node_id, step.attempt, step.dispatched_at IS NOT NULL AS again,
        (SELECT steps FROM room) AS room, {kind},
        statement_timestamp() - step.ready_at AS waited
    FROM candidates
    LEFT JOIN sent ON sent.run_id = candidates.id
    CROSS JOIN LATERAL (
        SELECT node_id, attempt, dispatched_at, ready_at,
            row_number() OVER (ORDER BY node_id) AS turn
        FROM steps WHERE run_id = candidates.id AND state = 'ready' AND (
            dispatched_at IS NULL OR dispatched_at < now() - make_interval(secs => :interval)
        )
        ORDER BY node_id LIMIT :batch
    ) AS step
    ORDER BY {order}
    LIMIT (SELECT steps FROM room)
"""
# LIMIT 1 also makes PostgreSQL look at the steps of one run after another. With EXISTS, it compared
# all ready steps with each run, as long as its statistics knew of only a few.
CANDIDATES = """
    SELECT id, claimed_at, created_at FROM runs CROSS JOIN LATERAL (
        SELECT retries FROM steps WHERE run_id = runs.id AND state = 'ready' AND (
            dispatched_at IS NULL
            OR dispatched_at < now() - make_interval(secs => :interval)
        )
        ORDER BY node_id LIMIT 1
    ) AS next_step
    WHERE state = 'running' AND NOT parked AND id <> ALL(CAST(:aside AS uuid[])) {condition}
    ORDER BY claimed_at NULLS FIRST, created_at, id
    LIMIT CAST(:places AS integer) + CAST(:batch AS integer)
"""
RANK = """
    coalesce(sent.steps, 0) + step.turn,
    candidates.claimed_at NULLS FIRST, candidates.created_at, candidates.id
"""
WAITING = text(
    SEARCH.format(
        candidates=CANDIDATES.format(condition=""),
        kind="false AS is_retry, false AS has_retries",
        order=RANK,
    )
)
# Runs whose next step is tried again and all others are ranked separately and take turns. If not,
# very many that become due together would all go before the second step of a new one. Only the next
# step decides, so that nobody has to look for a retry among thousands of ready steps. Without any
# retry, this would look through all active runs for one. So it is only used while there are some.
WAITING_IN_TURN = text(
    SEARCH.format(
        candidates=f"""
            SELECT is_retry, run.* FROM (VALUES (false), (true)) AS kind (is_retry)
            CROSS JOIN LATERAL (
                {CANDIDATES.format(condition="AND (retries > 0) = is_retry")}
            ) AS run
        """,  # noqa: S608 - only the constants above
        kind="is_retry, (SELECT bool_or(is_retry) FROM candidates) AS has_retries",
        order=f"""
            row_number() OVER (PARTITION BY is_retry ORDER BY {RANK}), is_retry = :last_was_retry
        """,
    )
)

# The attempt has to be the one that was sent, so a late answer can't mark a newer one. A locked
# step is being claimed or cancelled at this moment. Skipping it means that nothing ever waits
# here while holding other locks, so that nothing can deadlock. At worst it is sent once more.
RECORD = text("""
    UPDATE steps SET dispatched_at = clock_timestamp()
    FROM (
        SELECT run_id, node_id FROM steps
        JOIN unnest(CAST(:runs AS uuid[]), CAST(:nodes AS text[]), CAST(:attempts AS integer[]))
            AS sent (run_id, node_id, attempt) USING (run_id, node_id)
        WHERE state = 'ready' AND steps.attempt = sent.attempt - 1
        FOR UPDATE OF steps SKIP LOCKED
    ) AS free
    WHERE steps.run_id = free.run_id AND steps.node_id = free.node_id
""")

FORGET = text("""
    UPDATE steps SET dispatched_at = NULL
    FROM (
        SELECT run_id, node_id FROM steps WHERE state = 'ready' AND dispatched_at IS NOT NULL
        FOR UPDATE SKIP LOCKED
    ) AS free
    WHERE steps.run_id = free.run_id AND steps.node_id = free.node_id
""")


@dataclass(frozen=True)
class Waiting:
    message: StepMessage
    again: bool  # It was sent before, but nobody claimed it.
    ready_since: float | None  # By the monotonic clock of this process.


class Dispatcher:
    def __init__(self, storage: Storage, stream: TaskStream) -> None:
        self.storage = storage
        self.stream = stream
        self._clean_at = 0.0
        self._last_was_retry = False
        self._is_all = True  # Whether the last search found everything that is waiting.

    async def work(self) -> bool:
        waiting = await self.find()
        # While there is something to send, sending shows whether the stream exists.
        if (not waiting or not self.stream.is_open.is_set()) and await self._repair():
            return True
        # No transaction is open while messages are sent, however long Redis takes.
        more = await self._send(waiting) if waiting else False
        await self._clean()
        return more

    async def _send(self, waiting: Sequence[Waiting]) -> bool:
        monitor = self.storage.monitor
        try:
            added = await self.stream.submit([step.message for step in waiting])
        except Exception as error:
            # Any of them may have arrived. All stay unrecorded, and are sent again.
            monitor.report(Happened.SENDING_FAILED, error, number=len(waiting))
            raise
        confirmed_at = monotonic()
        sent = [step for step, success in zip(waiting, added, strict=True) if success]
        for step in sent:
            about = step.message.about
            monitor.report(Happened.MESSAGE_SENT, "again" if step.again else "first", about)
            if not step.again and step.ready_since is not None:
                seconds = confirmed_at - step.ready_since
                monitor.observe("flowforge_step_phase_seconds", seconds, phase="dispatch")
        await self.record([step.message for step in sent])
        if missing := len(waiting) - len(sent):
            is_gone = not self.stream.is_open.is_set()
            cause: Cause = "missing" if is_gone else "refused"
            monitor.report(Happened.SENDING_FAILED, "not_added", number=missing, cause=cause)
            return is_gone  # Then it can be repaired at once.
        return not self._is_all

    async def find(self) -> list[Waiting]:
        """Choose what to send next, in turn from all runs and no more than there is room for."""
        settings = self.storage.settings
        in_turn, self.storage.has_retries = self.storage.has_retries, False
        values: dict[str, Any] = {
            "interval": settings.engine_reconcile_seconds,
            "aside": self.storage.aside,
            "batch": settings.engine_dispatch_batch,
            "places": settings.engine_dispatch_backlog,
        }
        if in_turn:
            values["last_was_retry"] = self._last_was_retry
        still_has_retries = in_turn
        try:
            async with self.storage.transaction("search") as session:
                await session.connection()  # The wait for one doesn't belong to the age of a step.
                asked_at = monotonic()
                found = (
                    await session.execute(WAITING_IN_TURN if in_turn else WAITING, values)
                ).all()
            if found:
                still_has_retries = found[0].has_retries
                self._last_was_retry = found[-1].is_retry
        finally:
            # Some may have been woken during the search, too late for it to see them.
            self.storage.has_retries |= still_has_retries
        self._is_all = not found or len(found) < found[0].room
        return [
            Waiting(
                StepMessage(run_id=run, node_id=node, attempt=attempt + 1),
                again,
                None if waited is None else asked_at - waited.total_seconds(),
            )
            for run, node, attempt, again, *_, waited in found
        ]

    async def listen(self) -> bool:
        """Look again when a worker calls. In between, the dispatcher looks regularly."""
        if await self.stream.wait_for_signal():
            self.storage.dispatch.set()
        return True  # The waiting was the pause.

    async def record(self, messages: Sequence[StepMessage]) -> None:
        """Remember when these were sent. Those that were claimed meanwhile don't need it."""
        if messages:
            values = {
                "runs": [message.run_id for message in messages],
                "nodes": [message.node_id for message in messages],
                "attempts": [message.attempt for message in messages],
            }
            async with self.storage.transaction("record") as session:
                await session.execute(RECORD, values)

    async def _repair(self) -> bool:
        """Create the stream and the group again if they are gone."""
        found = await self.stream.inspect()
        if found is Found.COMPLETE:
            return False
        if found is Found.NOTHING:
            # Before creating it: if this fails, the loss is noticed again.
            async with self.storage.transaction("record") as session:
                await session.execute(FORGET)
        await self.stream.create()
        self.storage.monitor.report(Happened.STREAM_CREATED, found.value)
        return True

    async def _clean(self) -> None:
        if monotonic() < self._clean_at:
            return
        interval = self.storage.settings.engine_reconcile_seconds
        self._clean_at = monotonic() + interval
        if expired := await self.stream.expire(EXPIRY_INTERVALS * interval):
            self.storage.monitor.report(
                Happened.MESSAGES_EXPIRED, about={"messages": expired}, number=expired
            )
        await self.stream.forget_consumers()
