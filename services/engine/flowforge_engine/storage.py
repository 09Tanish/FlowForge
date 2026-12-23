"""What the orchestrator and the worker have in common: transactions, plans and saved states.

Both hold no truth. Everything here is a copy that is checked against PostgreSQL before use.
"""

import asyncio
import logging
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Iterator
from contextlib import AbstractAsyncContextManager, contextmanager
from pathlib import Path
from time import monotonic
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from flowforge_core.builtin import BUILTIN_TYPES
from flowforge_core.definition import WorkflowDefinition
from flowforge_core.json_values import parse_strictly
from flowforge_core.planning import ExecutionPlan, plan_execution
from flowforge_engine.config import EngineSettings
from flowforge_shared.database import is_unavailable, transaction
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
    """Say which run is the problem, unless it is the database."""
    try:
        yield
    except Exception as error:
        if is_unavailable(error):
            raise
        raise UnusableRunError(run_id) from error


class Storage:
    def __init__(self, engine: AsyncEngine, settings: EngineSettings) -> None:
        self.engine = engine
        self.settings = settings
        self.states: Cache[UUID, SavedRun] = Cache()
        self._plans: Cache[tuple[UUID, int], ExecutionPlan] = Cache()
        self._aside: dict[UUID, float] = {}

    def transaction(self) -> AbstractAsyncContextManager[AsyncSession]:
        return transaction(self.engine, self.settings.database_timeout_seconds)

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
            return plan_execution(parse_strictly(WorkflowDefinition, document), BUILTIN_TYPES)

        plan = await asyncio.to_thread(prepare)
        self._plans.put((workflow_id, version), plan, len(plan.order))
        return plan

    def keep(self, saved: SavedRun) -> None:
        """Remember a state. Only after its transaction was committed."""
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


class Loop:
    """Repeats some work until the engine stops, whatever goes wrong."""

    def __init__(self, name: str, storage: Storage, stopping: asyncio.Event) -> None:
        self.name = name
        self.storage = storage
        self.stopping = stopping
        self.wake = asyncio.Event()  # Ends a pause early.
        directory = storage.settings.engine_health_directory
        self._health_file: Path | None = directory / name if directory else None

    async def run(self, work: Callable[[], Awaitable[bool]]) -> None:
        """Work returns whether there may be more to do at once. Otherwise there is a pause."""
        failures = 0
        while not self.stopping.is_set():
            self.wake.clear()
            try:
                more = await work()
            except UnusableRunError as error:
                # Without a pause: many such runs would otherwise hold up all the others.
                self.storage.set_aside(error.run_id)
                logger.error(
                    "This run can't be continued", exc_info=error, extra={"run_id": error.run_id}
                )
                continue
            except Exception as error:
                failures += 1
                self._report(error, failures)
                await self.pause(min(0.5 * 2**failures, MAX_PAUSE_SECONDS))
                continue
            if failures:
                logger.info("Working again", extra={"loop": self.name})
            failures = 0
            if self._health_file:
                self._health_file.touch()
            if not more:
                await self.pause(self.storage.settings.engine_poll_seconds)

    async def pause(self, seconds: float) -> None:
        try:
            async with asyncio.timeout(seconds):
                await self.wake.wait()
        except TimeoutError:
            pass

    def _report(self, error: Exception, failures: int) -> None:
        if is_unavailable(error):
            if failures == 1:  # Not again for every attempt while it is down.
                logger.error("PostgreSQL did not answer", exc_info=error)
        else:
            logger.error("Engine work failed", exc_info=error, extra={"loop": self.name})
