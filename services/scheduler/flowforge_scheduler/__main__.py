"""Run the scheduler: python -m flowforge_scheduler"""

import asyncio

from flowforge_scheduler.config import SchedulerSettings
from flowforge_scheduler.main import run_until_signal
from flowforge_shared.config import load_settings
from flowforge_shared.logging import configure_logging


def main() -> None:
    configure_logging()  # So that a configuration error is logged as JSON too.
    settings = load_settings(SchedulerSettings)
    configure_logging(settings.log_level)
    asyncio.run(run_until_signal(settings))


if __name__ == "__main__":
    main()
