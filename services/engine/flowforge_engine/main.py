"""Starts and stops the parts of the engine."""

import asyncio
import logging
import signal
from collections.abc import Awaitable
from importlib.metadata import version
from uuid import uuid4

from flowforge_engine.config import EngineSettings
from flowforge_engine.dispatcher import Dispatcher
from flowforge_engine.handlers import BUILTIN_HANDLERS, Handlers
from flowforge_engine.orchestrator import Orchestrator
from flowforge_engine.storage import Loop, Storage
from flowforge_engine.stream import TaskStream
from flowforge_engine.worker import Worker
from flowforge_shared.database import create_engine

logger = logging.getLogger(__name__)


class StuckError(Exception):
    """Handlers that never end hold every place. A new process has to continue."""


async def run_engine(
    settings: EngineSettings, stopping: asyncio.Event, handlers: Handlers = BUILTIN_HANDLERS
) -> None:
    """Execute runs until told to stop. Raises StuckError if only a restart can help."""
    database = create_engine(settings)
    storage = Storage(database, settings)
    orchestrator = Orchestrator(storage, handlers)
    owner = uuid4()
    stream = TaskStream(settings, owner)
    dispatcher = Dispatcher(storage, stream)
    orchestrator_loop = Loop("orchestrator", storage, stopping)
    dispatcher_loop = Loop("dispatcher", storage, stopping, storage.dispatch)
    worker_loop = Loop("worker", storage, stopping)
    loops = (orchestrator_loop, dispatcher_loop, worker_loop)
    worker = Worker(storage, handlers, worker_loop, stream, owner)
    extra = {"version": version("flowforge-engine"), "owner": owner}
    logger.info("Engine started", extra=extra)

    async def wake_at_the_end() -> None:
        await stopping.wait()
        for loop in loops:
            loop.wake.set()

    renewing = asyncio.create_task(worker.renew_regularly())
    waking = asyncio.create_task(wake_at_the_end())
    try:
        # They only share what is in PostgreSQL. If Redis hangs, only sending and receiving wait.
        await asyncio.gather(
            orchestrator_loop.run(orchestrator.work),
            dispatcher_loop.run(dispatcher.work),
            worker_loop.run(worker.work),
        )
        await _close("stream", stream.leave(), settings.dependency_timeout_seconds)
        await worker.finish()
        if worker.is_stuck:
            raise StuckError
    finally:
        renewing.cancel()
        waking.cancel()
        await asyncio.gather(
            _close("redis", stream.close(), settings.dependency_timeout_seconds),
            _close("postgres", database.dispose(), settings.dependency_timeout_seconds),
        )
        logger.info("Engine stopped", extra={"counts": storage.monitor.summary()})


async def _close(name: str, closing: Awaitable[None], limit: float) -> None:
    try:
        async with asyncio.timeout(limit):
            await closing
    except Exception:
        logger.exception("Not closed cleanly", extra={"dependency": name})


async def run_until_signal(settings: EngineSettings, handlers: Handlers = BUILTIN_HANDLERS) -> None:
    stopping = asyncio.Event()
    loop = asyncio.get_running_loop()
    for number in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(number, stopping.set)
    await run_engine(settings, stopping, handlers)
