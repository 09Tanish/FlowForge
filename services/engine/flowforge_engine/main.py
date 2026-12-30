"""Starts and stops the roles of the engine: the orchestrator, which also dispatches, and workers.

They can run in one process or in many. Either way they only meet in PostgreSQL and Redis.
"""

import asyncio
import gc
import logging
import signal
from collections.abc import Awaitable, Callable, Coroutine, Iterable, Mapping
from importlib.metadata import version
from time import monotonic
from typing import Any
from uuid import uuid4

from flowforge_engine.config import EngineSettings
from flowforge_engine.dispatcher import Dispatcher
from flowforge_engine.handlers import BUILTIN_HANDLERS, Handlers
from flowforge_engine.healthcheck import PARTS
from flowforge_engine.leadership import Leadership, Term
from flowforge_engine.monitoring import Monitor
from flowforge_engine.orchestrator import Orchestrator
from flowforge_engine.registry import Registration
from flowforge_engine.snapshot import showing_state
from flowforge_engine.storage import Loop, Storage, show_health
from flowforge_engine.stream import TaskStream
from flowforge_engine.worker import Worker
from flowforge_shared import metrics
from flowforge_shared.database import create_engine
from flowforge_shared.runs import close_database

logger = logging.getLogger(__name__)


class StuckError(Exception):
    """Handlers that never end hold every place. A new process has to continue."""


async def run_engine(
    settings: EngineSettings, stopping: asyncio.Event, handlers: Handlers = BUILTIN_HANDLERS
) -> None:
    """Do the work of the chosen role until told to stop.

    Raises StuckError if only a restart can help.
    """
    roles = {"orchestrator": run_orchestrator, "worker": run_worker}
    if settings.engine_role != "all":
        roles = {settings.engine_role: roles[settings.engine_role]}

    async def play(role: str) -> None:
        try:
            await roles[role](settings, stopping, handlers)
        finally:
            stopping.set()  # If one can't continue, then the process has to end.

    async with metrics.measuring(settings, settings.engine_role, version("flowforge-engine")):
        results = await asyncio.gather(*map(play, roles), return_exceptions=True)
    for error in results:
        if error:
            raise error


async def run_orchestrator(
    settings: EngineSettings, stopping: asyncio.Event, handlers: Handlers
) -> None:
    """Start runs, send their steps and recover what was lost, while no other process does it."""
    # Three loops use one connection each, and the leadership has its own. If there are metrics, the
    # snapshot borrows one for a moment.
    few = settings.model_copy(update={"database_pool_size": 3})
    database = create_engine(few, "flowforge-orchestrator")
    monitor = Monitor()
    stream = TaskStream(settings, uuid4())
    limit = settings.dependency_timeout_seconds

    async def lead(term: Term) -> None:
        # Everything is new in each term, because others may have changed every run meanwhile.
        storage = Storage(database, settings, monitor)
        orchestrator = Orchestrator(storage, handlers)
        dispatcher = Dispatcher(storage, stream)
        listener = Loop("listener", storage, term.over)
        loops: dict[Loop, Callable[[], Awaitable[bool | None]]] = {
            Loop("orchestrator", storage, term.over): orchestrator.work,
            Loop("recovery", storage, term.over): orchestrator.recover,
            Loop("dispatcher", storage, term.over, storage.dispatch): dispatcher.work,
            listener: lambda: listener.unless_stopping(dispatcher.listen()),
        }
        async with showing_state(storage, stream, term):
            await _run_while_active(term, loops, limit)

    leadership = Leadership(settings, stopping, lead)

    async def lead_or_wait() -> bool:
        led = await leadership.work()
        if not led:  # It is ready to take over, which is all that it has to be.
            show_health(settings, *PARTS["orchestrator"])
        return led

    loop = Loop("leadership", Storage(database, settings, monitor), stopping)
    about = {"role": "orchestrator", "version": version("flowforge-engine")}
    logger.info("Engine started", extra=about | {"event": "process_started"})
    waking = asyncio.create_task(_wake_at_the_end(stopping, [loop]))
    try:
        await loop.run(lead_or_wait)
    finally:
        waking.cancel()
        await asyncio.gather(
            _close("leadership", leadership.close(), limit),
            _close("redis", stream.close(), limit),
            _close("postgres", close_database(database), limit),
        )
        extra = about | {"event": "process_stopped", "counts": monitor.summary()}
        logger.info("Engine stopped", extra=extra)


async def _run_while_active(
    term: Term, loops: Mapping[Loop, Callable[[], Awaitable[bool | None]]], limit: float
) -> None:
    """They only share what is in PostgreSQL. If Redis hangs, only sending and listening wait.

    At the end, each may finish what it is doing within the time limit. What is cancelled then was
    saved completely or not at all.
    """

    async def run(loop: Loop, work: Callable[[], Awaitable[bool | None]]) -> None:
        async def work_if_active() -> bool:
            return term.check() and bool(await work())

        await loop.run(work_if_active)

    working = [asyncio.create_task(run(loop, work)) for loop, work in loops.items()]
    ending = asyncio.create_task(_wake_at_the_end(term.over, loops))
    await asyncio.wait([*working, ending], return_when=asyncio.FIRST_COMPLETED)
    done, late = await asyncio.wait(working, timeout=limit)
    for task in (ending, *late):
        task.cancel()
    await asyncio.gather(*done)  # Raises what no loop should have raised.


async def run_worker(settings: EngineSettings, stopping: asyncio.Event, handlers: Handlers) -> None:
    """Execute steps. Raises StuckError if only a restart can help."""
    database = create_engine(settings, "flowforge-worker")
    storage = Storage(database, settings)
    owner = uuid4()  # Of this process. Its leases and its entry in the registry have it too.
    stream = TaskStream(settings, owner)
    loop = Loop("worker", storage, stopping)
    worker = Worker(storage, handlers, loop, stream, owner)
    registration = Registration(storage, owner, handlers, lambda: worker.busy, stream.is_open)
    about = {"role": "worker", "owner": owner, "worker_name": settings.engine_worker_name}
    extra = about | {"event": "process_started", "version": version("flowforge-engine")}
    logger.info("Engine started", extra=extra)
    background = [
        asyncio.create_task(work)
        for work in (
            worker.renew_regularly(),
            worker.signal_regularly(),
            registration.report_regularly(),
            _wake_at_the_end(stopping, [loop]),
        )
    ]
    limit = settings.dependency_timeout_seconds
    outcome = "failed"
    try:
        # From here on, everything has a time limit: docs/architecture/graceful-shutdown.md
        working = asyncio.create_task(loop.run(worker.work))
        await stopping.wait()
        deadline = monotonic() + settings.engine_shutdown_seconds
        registration.drain()
        logger.info("Stopping, without taking new steps", extra=about | {"steps": worker.busy})
        await asyncio.wait([working], timeout=limit)
        working.cancel()  # A claim that hangs. If it was saved after all, its lease ends.
        await _close("stream", stream.leave(), limit)
        unfinished = await worker.finish(deadline - monotonic())
        outcome = "steps_left" if unfinished else "graceful"
        if worker.is_stuck:
            outcome = "stuck"
            raise StuckError
    finally:
        for task in background:
            task.cancel()
        await _close("registry", registration.say_goodbye(), limit)
        await asyncio.gather(
            _close("redis", stream.close(), limit),
            _close("postgres", close_database(database), limit),
        )
        extra = about | {"shutdown": outcome, "counts": storage.monitor.summary()}
        extra |= {"event": "process_stopped"}
        logger.info("Engine stopped", extra=extra)


async def _wake_at_the_end(stopping: asyncio.Event, loops: Iterable[Loop]) -> None:
    await stopping.wait()
    for loop in loops:
        loop.wake.set()


async def _close(name: str, closing: Coroutine[Any, Any, None], limit: float) -> None:
    """Try to close something, but go on after the time limit in any case.

    SQLAlchemy waits up to two more seconds for a connection when its statement is cancelled. That
    must not add up, so nobody waits for the cancelling here. asyncio.run does it once for all.
    """
    task = asyncio.create_task(closing)
    await asyncio.wait([task], timeout=limit)
    if not task.done():
        task.cancel()
        logger.error("Not closed in time", extra={"dependency": name})
    elif error := task.exception():
        logger.error("Not closed cleanly", exc_info=error, extra={"dependency": name})


async def run_until_signal(settings: EngineSettings, handlers: Handlers = BUILTIN_HANDLERS) -> None:
    # What is loaded by now stays for good. Without this, Python looks through all of it again and
    # again, and everything in this process stands still for about 0.1 s each time.
    gc.freeze()
    stopping = asyncio.Event()
    loop = asyncio.get_running_loop()
    for number in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(number, stopping.set)
    await run_engine(settings, stopping, handlers)
