"""Starts and stops the parts of the engine."""

import asyncio
import logging
import signal
from importlib.metadata import version

from flowforge_engine.config import EngineSettings
from flowforge_engine.handlers import BUILTIN_HANDLERS, Handlers
from flowforge_engine.orchestrator import Orchestrator
from flowforge_engine.storage import Loop, Storage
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
    worker_loop = Loop("worker", storage, stopping)
    orchestrator_loop = Loop("orchestrator", storage, stopping)
    worker = Worker(storage, handlers, worker_loop)
    extra = {"version": version("flowforge-engine"), "owner": worker.owner}
    logger.info("Engine started", extra=extra)

    async def wake_at_the_end() -> None:
        await stopping.wait()
        worker_loop.wake.set()
        orchestrator_loop.wake.set()

    renewing = asyncio.create_task(worker.renew_regularly())
    waking = asyncio.create_task(wake_at_the_end())
    try:
        await asyncio.gather(orchestrator_loop.run(orchestrator.work), worker_loop.run(worker.work))
        await worker.finish()
        if worker.is_stuck:
            raise StuckError
    finally:
        renewing.cancel()
        waking.cancel()
        try:
            async with asyncio.timeout(settings.dependency_timeout_seconds):
                await database.dispose()
        except Exception:
            logger.exception("Connections did not close cleanly")
        logger.info("Engine stopped")


async def run_until_signal(settings: EngineSettings, handlers: Handlers = BUILTIN_HANDLERS) -> None:
    stopping = asyncio.Event()
    loop = asyncio.get_running_loop()
    for number in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(number, stopping.set)
    await run_engine(settings, stopping, handlers)
