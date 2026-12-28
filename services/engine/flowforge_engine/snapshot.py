"""How much there is at this moment, for GET /metrics: only the active orchestrator asks for it.

It must never get in the way of the real work. So it only reads, waits for no lock, and PostgreSQL
ends each query after a second. If something fails, the last numbers stay, and
flowforge_snapshot_age_seconds says how old they are: docs/architecture/metrics-catalogue.md
"""

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from functools import partial
from time import monotonic

from sqlalchemy import TextClause, text

from flowforge_engine.leadership import Term
from flowforge_engine.storage import Storage
from flowforge_engine.stream import TaskStream
from flowforge_shared.metric_catalogue import TABLES

logger = logging.getLogger(__name__)

INTERVAL_SECONDS = 15.0
RARE_SECONDS = 300.0  # For what costs more and changes slowly.
RARE_AGAIN_SECONDS = 60.0  # After a failure. A query that is always too slow stays rare too.
QUERY_SECONDS = 1.0

# With old statistics, PostgreSQL sometimes read all runs instead of using an index. Without that
# choice it takes a query for very expensive, and would spend time on compiling it.
LIMITS = text(f"""
    SELECT set_config('statement_timeout', '{int(QUERY_SECONDS * 1000)}', true),
        set_config('lock_timeout', '50', true), set_config('transaction_read_only', 'on', true),
        set_config('enable_seqscan', 'off', true), set_config('jit', 'off', true)
""")

# Each column is a metric without its prefix, and after the point the value of its label.
# Only what hasn't ended is read, each through a small index of its own. The open attempts are the
# steps in progress, which have no index. A worker that was killed can't say so: what counts is when
# its last report expires, as in GET /operations.
STATE = text("""
    SELECT
        pending.runs AS "runs.pending",
        running.active AS "runs.running",
        running.parked AS "runs.parked",
        greatest(0, extract(epoch FROM now() - pending.since)) AS oldest_pending_run_seconds,
        ready.steps AS "steps.ready",
        leases.active + leases.expired AS "steps.running",
        waiting.steps AS "steps.waiting",
        greatest(0, extract(epoch FROM now() - ready.since)) AS oldest_ready_step_seconds,
        waiting.overdue AS steps_overdue,
        greatest(0, extract(epoch FROM now() - waiting.since)) AS oldest_overdue_step_seconds,
        leases.active AS "leases.active",
        leases.expired AS "leases.expired",
        registry.starting AS "workers.starting",
        registry.healthy AS "workers.healthy",
        registry.draining AS "workers.draining",
        registry.total - registry.starting - registry.healthy - registry.draining
            AS "workers.offline",
        greatest(0, extract(epoch FROM now() - registry.oldest)) AS worker_heartbeat_age_seconds
    FROM
        (SELECT count(*) AS runs, min(created_at) AS since FROM runs WHERE state = 'pending')
            AS pending,
        (
            SELECT count(*) FILTER (WHERE NOT parked) AS active,
                count(*) FILTER (WHERE parked) AS parked
            FROM runs WHERE state = 'running'
        ) AS running,
        (SELECT count(*) AS steps, min(ready_at) AS since FROM steps WHERE state = 'ready')
            AS ready,
        (
            SELECT count(*) AS steps, count(*) FILTER (WHERE retry_at <= now()) AS overdue,
                min(retry_at) AS since
            FROM steps WHERE state = 'waiting'
        ) AS waiting,
        (
            SELECT count(*) FILTER (WHERE lease_expires_at >= now()) AS active,
                count(*) FILTER (WHERE lease_expires_at < now()) AS expired
            FROM step_attempts WHERE outcome IS NULL
        ) AS leases,
        (
            SELECT count(*) AS total,
                count(*) FILTER (WHERE state = 'starting' AND expires_at >= now()) AS starting,
                count(*) FILTER (WHERE state = 'healthy' AND expires_at >= now()) AS healthy,
                count(*) FILTER (WHERE state = 'draining' AND expires_at >= now()) AS draining,
                min(heartbeat_at) FILTER (WHERE state <> 'offline' AND expires_at >= now())
                    AS oldest
            FROM workers
        ) AS registry
""")
# Connections of all databases, because the limit is for the whole server. A user who may not see
# the sessions of others, which pg_read_all_stats allows, only counts its own.
SERVER = text("""
    SELECT
        count(*) FILTER (WHERE state NOT LIKE 'idle%') AS "db_server_connections.active",
        count(*) FILTER (WHERE state = 'idle') AS "db_server_connections.idle",
        count(*) FILTER (WHERE state LIKE 'idle in transaction%')
            AS "db_server_connections.idle_in_transaction",
        current_setting('max_connections')::integer AS "db_server_connections.limit",
        count(*) FILTER (WHERE wait_event_type = 'Lock') AS db_server_waiting,
        greatest(0, extract(epoch FROM clock_timestamp()
            - min(xact_start) FILTER (WHERE pid <> pg_backend_pid())
        )) AS db_oldest_transaction_seconds,
        (SELECT deadlocks FROM pg_stat_database WHERE datname = current_database())
            AS db_deadlocks_total,
        (SELECT xact_rollback FROM pg_stat_database WHERE datname = current_database())
            AS db_rollbacks_total
    FROM pg_stat_activity WHERE backend_type = 'client backend'
""")
SIZES = text(
    "SELECT " + ", ".join(f"pg_total_relation_size('{t}') AS \"db_size_bytes.{t}\"" for t in TABLES)
)
# The same as review=open in GET /failures.
FAILURES = text("""
    SELECT count(*) AS failures_open FROM runs
    WHERE state = 'failed' AND NOT EXISTS (SELECT 1 FROM run_reviews WHERE run_id = runs.id)
""")

Values = dict[str, float | Mapping[str, float]]


@asynccontextmanager
async def showing_state(storage: Storage, stream: TaskStream, term: Term) -> AsyncIterator[None]:
    """Say that this process is the active one, and what there is, as long as the term lasts."""
    monitor = storage.monitor
    if not monitor.is_measuring():
        yield
        return
    monitor.lead(term.is_running)
    limit = storage.settings.engine_max_active_runs
    monitor.publish({"flowforge_runs_limit": limit}, renews_age=False)
    collecting = asyncio.create_task(Snapshot(storage, stream, term).collect_regularly())
    try:
        yield
    finally:
        monitor.stop_leading()
        collecting.cancel()  # Without waiting: ending a connection that hangs takes seconds.


class Snapshot:
    def __init__(self, storage: Storage, stream: TaskStream, term: Term) -> None:
        self._storage = storage
        self._stream = stream
        self._term = term
        self._failing: set[str] = set()
        self._rare_at = 0.0

    async def collect_regularly(self) -> None:
        while self._term.is_running():
            await self.collect()
            await asyncio.sleep(INTERVAL_SECONDS)

    async def collect(self) -> None:
        """Each part by itself, so that one that fails doesn't hide the others."""
        parts: dict[str, Callable[[], Awaitable[Values]]] = {
            "state": partial(self._ask, STATE),
            "server": partial(self._ask, SERVER),
            "stream": self._ask_redis,
        }
        # A list, because all of them have to be tried.
        if all([await self._publish(name, ask) for name, ask in parts.items()]):
            self._storage.monitor.publish({})  # Only now everything is new.
        if monotonic() >= self._rare_at:
            rare: dict[str, TextClause] = {"db_size_bytes": SIZES, "failures_open": FAILURES}
            works = all([await self._publish_rare(*part) for part in rare.items()])
            self._rare_at = monotonic() + (RARE_SECONDS if works else RARE_AGAIN_SECONDS)

    async def _publish_rare(self, metric: str, query: TextClause) -> bool:
        """The age is that of the other numbers. So nothing is shown instead of an old one."""
        works = await self._publish(metric, partial(self._ask, query))
        if not works and self._term.is_running():
            self._storage.monitor.publish({f"flowforge_{metric}": {}}, renews_age=False)
        return works

    async def _publish(self, part: str, ask: Callable[[], Awaitable[Values]]) -> bool:
        try:
            values = await ask()
        except Exception as error:
            if part not in self._failing:  # Not again for every snapshot of an outage.
                logger.warning("Numbers are missing", exc_info=error, extra={"part": part})
            self._failing.add(part)
            return False
        self._failing.discard(part)
        if self._term.is_running():  # Otherwise another term may have begun in this process.
            self._storage.monitor.publish(values, renews_age=False)
        return True

    async def _ask(self, query: TextClause) -> Values:
        # Also limits the wait for a connection and for a server that doesn't answer at all.
        async with asyncio.timeout(2 * QUERY_SECONDS), self._storage.transaction("snapshot") as s:
            await s.execute(LIMITS)
            row = (await s.execute(query)).one()._mapping
        values: dict[str, float] = {}
        labelled: dict[str, dict[str, float]] = {}
        for column, value in row.items():
            name, _, label = column.partition(".")
            if label:
                labelled.setdefault(f"flowforge_{name}", {})[label] = float(value)
            else:
                values[f"flowforge_{name}"] = float(value)
        return {**values, **labelled}

    async def _ask_redis(self) -> Values:
        return {"flowforge_stream_messages": await self._stream.state()}
