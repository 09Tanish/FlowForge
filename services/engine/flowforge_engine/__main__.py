"""Run the engine: python -m flowforge_engine. ENGINE_ROLE says which part of it."""

import asyncio

from flowforge_engine.config import EngineSettings
from flowforge_engine.main import run_until_signal
from flowforge_shared.config import load_settings
from flowforge_shared.logging import configure_logging


def main() -> None:
    configure_logging()  # So that a configuration error is logged as JSON too.
    settings = load_settings(EngineSettings)
    configure_logging(settings.log_level)
    asyncio.run(run_until_signal(settings))


if __name__ == "__main__":
    main()
