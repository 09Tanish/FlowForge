"""Runs the scheduler until it is told to stop. It needs PostgreSQL and nothing else."""

import asyncio
import logging
import signal
from contextlib import suppress
from importlib.metadata import version
from time import monotonic
from uuid import UUID

from flowforge_scheduler.config import SchedulerSettings
from flowforge_scheduler.healthcheck import HEALTH_FILE
from flowforge_scheduler.occurrences import UnhandledScheduleError, handle_next, seconds_until_next
from flowforge_scheduler.retention import Retention
from flowforge_shared.database import create_engine, is_unavailable
from flowforge_shared.runs import close_database

logger = logging.getLogger(__name__)

# A schedule that failed is left alone for this long, so that it doesn't stop all others.
ASIDE_SECONDS = 60.0
MAX_PAUSE_SECONDS = 5.0


async def run_scheduler(settings: SchedulerSettings, stopping: asyncio.Event) -> None:
    database = create_engine(settings, "flowforge-scheduler")
    aside: dict[UUID, float] = {}  # Until when, by monotonic().
    retention = Retention()
    about = {"version": version("flowforge-scheduler")}

    async def work() -> None:
        failures = 0
        while not stopping.is_set():
            try:
                now = monotonic()
                for schedule_id in [one for one, until in aside.items() if until <= now]:
                    del aside[schedule_id]
                busy = await handle_next(database, settings, list(aside))
                if not busy and settings.retention_enabled:
                    busy = await retention.delete_some(database, settings)
                pause = 0.0
                if not busy:
                    pause = await seconds_until_next(database, settings, list(aside))
                if settings.scheduler_health_directory:
                    (settings.scheduler_health_directory / HEALTH_FILE).touch()
                failures = 0
            except Exception as error:
                failures += 1
                pause = min(0.1 * 2 ** min(failures, 10), MAX_PAUSE_SECONDS)
                _report(error, aside)
            if pause:
                with suppress(TimeoutError):
                    await asyncio.wait_for(stopping.wait(), pause)

    logger.info("Scheduler started", extra=about)
    working = asyncio.create_task(work())
    ending = asyncio.create_task(stopping.wait())
    try:
        await asyncio.wait([working, ending], return_when=asyncio.FIRST_COMPLETED)
        # What is cancelled after this was saved completely or not at all.
        await asyncio.wait([working], timeout=settings.dependency_timeout_seconds)
    finally:
        working.cancel()
        ending.cancel()
        with suppress(TimeoutError):
            async with asyncio.timeout(settings.dependency_timeout_seconds):
                await close_database(database)
        logger.info("Scheduler stopped", extra=about)


def _report(error: Exception, aside: dict[UUID, float]) -> None:
    cause = error.__cause__ if isinstance(error, UnhandledScheduleError) else error
    if isinstance(cause, Exception) and is_unavailable(cause):
        logger.warning("PostgreSQL did not answer", extra={"dependency": "postgres"})
        return
    about = {}
    if isinstance(error, UnhandledScheduleError):
        aside[error.schedule_id] = monotonic() + ASIDE_SECONDS
        about = {"schedule_id": error.schedule_id}
    logger.error("The scheduler could not do its work", exc_info=error, extra=about)


async def run_until_signal(settings: SchedulerSettings) -> None:
    stopping = asyncio.Event()
    loop = asyncio.get_running_loop()
    for number in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(number, stopping.set)
    await run_scheduler(settings, stopping)
