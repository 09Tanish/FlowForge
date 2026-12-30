"""What the parts of a role have in common: transactions, plans, saved states and signals.

The orchestrator and the worker each have their own, also within one process. They only meet in
PostgreSQL and Redis. Nothing here holds any truth. Everything is a copy that is checked against
PostgreSQL before use.
"""

import asyncio
import logging
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Coroutine, Iterator
from contextlib import AbstractAsyncContextManager, contextmanager
from time import monotonic, time
from typing import Any
from uuid import UUID

from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from flowforge_core.builtin import BUILTIN_TYPES
from flowforge_core.definition import read_definition
from flowforge_core.planning import ExecutionPlan, plan_execution
from flowforge_engine.config import EngineSettings
from flowforge_engine.monitoring import Happened, Monitor
from flowforge_shared.database import is_locked, is_unavailable, transaction
from flowforge_shared.metric_catalogue import LOOPS
from flowforge_shared.redis import is_redis_unavailable
from flowforge_shared.runs import SavedRun
from flowforge_shared.tables import WorkflowVersion

logger = logging.getLogger(__name__)

MAX_CACHED_STEPS = 50_000  # Of all plans, and again of all states. About 200 MiB.
MAX_PAUSE_SECONDS = 5.0
SET_ASIDE_SECONDS = 60.0


class Cache[Key, Value]:
    """Keeps what was used last, up to a total number of steps."""

    def __init__(self, max_steps: int = MAX_CACHED_STEPS) -> None:
        self._max_steps = max_steps
        self._steps = 0
        self._entries: OrderedDict[Key, tuple[Value, int]] = OrderedDict()

    def get(self, key: Key) -> Value | None:
        if key not in self._entries:
            return None
        self._entries.move_to_end(key)
        return self._entries[key][0]

    def put(self, key: Key, value: Value, steps: int) -> None:
        self.remove(key)
        self._entries[key] = (value, steps)
        self._steps += steps
        while self._steps > self._max_steps and len(self._entries) > 1:
            _, (_, removed) = self._entries.popitem(last=False)
            self._steps -= removed

    def remove(self, key: Key) -> None:
        if key in self._entries:
            self._steps -= self._entries.pop(key)[1]


class UnusableRunError(Exception):
    """A run that can't be continued, such as one with an unknown node type."""

    def __init__(self, run_id: UUID) -> None:
        super().__init__()
        self.run_id = run_id


@contextmanager
def blaming(run_id: UUID) -> Iterator[None]:
    """Say which run is the problem, unless it is the database or somebody who uses the run."""
    try:
        yield
    except Exception as error:
        if is_unavailable(error) or is_locked(error):
            raise
        raise UnusableRunError(run_id) from error


class Storage:
    def __init__(
        self, engine: AsyncEngine, settings: EngineSettings, monitor: Monitor | None = None
    ) -> None:
        self.engine = engine
        self.settings = settings
        self.states: Cache[UUID, SavedRun] = Cache()
        self._plans: Cache[tuple[UUID, int], ExecutionPlan] = Cache()
        self._aside: dict[UUID, float] = {}
        self.monitor = monitor or Monitor()
        # Set when the dispatcher may have something to do. In a worker this becomes a signal to the
        # other process. It only saves time: the dispatcher looks regularly anyway.
        self.dispatch = asyncio.Event()
        # Whether retries may be ready, so that the dispatcher has to look for them separately.
        self.has_retries = True

    def transaction(self, operation: str = "request") -> AbstractAsyncContextManager[AsyncSession]:
        return transaction(self.engine, self.settings.database_timeout_seconds, operation)

    async def plan(self, session: AsyncSession, workflow_id: UUID, version: int) -> ExecutionPlan:
        """Load and prepare a version. It never changes, so one plan serves all of its runs."""
        if known := self._plans.get((workflow_id, version)):
            return known
        document = await session.scalar(
            select(WorkflowVersion.definition).where(
                WorkflowVersion.workflow_id == workflow_id, WorkflowVersion.version == version
            )
        )

        def prepare() -> ExecutionPlan:
            return plan_execution(read_definition(document), BUILTIN_TYPES)

        plan = await asyncio.to_thread(prepare)
        self._plans.put((workflow_id, version), plan, len(plan.order))
        return plan

    def keep_when_committed(self, session: AsyncSession, saved: SavedRun) -> None:
        """Remember a state from the moment of the commit, and never without one.

        Whoever waits for the lock on the run continues at that moment, and asks for the state. At
        the end of the transaction it would be too late: returning the connection takes longer.
        """
        event.listen(session.sync_session, "after_commit", lambda _: self.keep(saved), once=True)

    def keep(self, saved: SavedRun) -> None:
        if saved.execution.run.is_terminal:
            self.states.remove(saved.id)
        else:
            self.states.put(saved.id, saved, len(saved.execution.steps))

    def set_aside(self, run_id: UUID) -> None:
        """Leave a run alone for a while, so that it can't keep the engine from the others."""
        self.states.remove(run_id)
        self._aside[run_id] = monotonic() + SET_ASIDE_SECONDS

    @property
    def aside(self) -> list[UUID]:
        now = monotonic()
        self._aside = {run_id: until for run_id, until in self._aside.items() if until > now}
        return list(self._aside)


def show_health(settings: EngineSettings, *names: str) -> None:
    """For healthcheck.py, which runs in another process."""
    if directory := settings.engine_health_directory:
        for name in names:
            (directory / name).touch()


class Loop:
    """Repeats some work until the engine stops, whatever goes wrong."""

    def __init__(
        self,
        name: str,
        storage: Storage,
        stopping: asyncio.Event,
        wake: asyncio.Event | None = None,
    ) -> None:
        self.name = name
        self.storage = storage
        self.stopping = stopping
        self.wake = wake or asyncio.Event()  # Ends a pause early.
        self._is_measured = name in LOOPS
        self._waited = 0.0

    async def run(self, work: Callable[[], Awaitable[bool]]) -> None:
        """Work returns whether there may be more to do at once. Otherwise there is a pause."""
        failures = 0
        without_redis = False
        failing_since = 0.0
        while not self.stopping.is_set():
            self.wake.clear()
            try:
                more = await self._pass(work)
            except UnusableRunError as error:
                # Without a pause: many such runs would otherwise hold up all the others.
                self.storage.set_aside(error.run_id)
                logger.error(
                    "This run can't be continued", exc_info=error, extra={"run_id": error.run_id}
                )
                continue
            except Exception as error:
                failures += 1
                failing_since = failing_since if failures > 1 else monotonic()
                without_redis = is_redis_unavailable(error)
                self._report(error, failures)
                await self.pause(min(0.5 * 2**failures, MAX_PAUSE_SECONDS))
                continue
            if failures:
                outage = round((monotonic() - failing_since) * 1000)
                about = {"event": "dependency_back", "loop": self.name, "outage_ms": outage}
                logger.info("Working again", extra=about)
                if without_redis:
                    self.storage.monitor.report(Happened.REDIS_RECOVERED, about={"loop": self.name})
            failures = 0
            show_health(self.storage.settings, self.name)
            if self._is_measured:
                self.storage.monitor.show(
                    "flowforge_loop_last_success_seconds", time(), loop=self.name
                )
            if not more:
                await self.pause(self.storage.settings.engine_poll_seconds)

    async def _pass(self, work: Callable[[], Awaitable[bool]]) -> bool:
        """Measure it, whether it succeeds or not, but without waiting in `unless_stopping`."""
        began, self._waited = monotonic(), 0.0
        try:
            return await work()
        finally:
            if self._is_measured:
                lasted = monotonic() - began - self._waited
                self.storage.monitor.observe("flowforge_loop_pass_seconds", lasted, loop=self.name)

    async def unless_stopping[T](self, action: Coroutine[Any, Any, T]) -> T | None:
        """Do something that may take long, but give it up when the engine stops."""
        began = monotonic()
        working = asyncio.create_task(action)
        stopping = asyncio.create_task(self.stopping.wait())
        try:
            await asyncio.wait({working, stopping}, return_when=asyncio.FIRST_COMPLETED)
            return working.result() if working.done() else None
        finally:
            stopping.cancel()
            working.cancel()
            await asyncio.gather(working, stopping, return_exceptions=True)
            self._waited += monotonic() - began

    async def pause(self, seconds: float) -> None:
        try:
            async with asyncio.timeout(seconds):
                await self.wake.wait()
        except TimeoutError:
            pass

    def _report(self, error: Exception, failures: int) -> None:
        if is_redis_unavailable(error) or is_unavailable(error):
            name = "Redis" if is_redis_unavailable(error) else "PostgreSQL"
            if failures == 1:  # Not again for every attempt while it is down.
                about = {"event": "dependency_lost", "dependency": name, "loop": self.name}
                logger.error(f"{name} did not answer", exc_info=error, extra=about)
        else:
            logger.error("Engine work failed", exc_info=error, extra={"loop": self.name})
