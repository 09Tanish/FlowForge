"""A worker whose node for passing data through takes HANDLER_SECONDS, and says that it ran.

The real nodes only take milliseconds, so nothing would ever be in progress when a demonstration
interferes. compose.slow.yml starts this in the container instead of the engine's own command. The
product has no such option. Everything else is the released worker.
"""

import asyncio
import logging
import os
import time
from collections.abc import Mapping
from typing import Any

from flowforge_engine.config import EngineSettings
from flowforge_engine.handlers import BUILTIN_HANDLERS, Handler, Task
from flowforge_engine.main import run_until_signal
from flowforge_shared.logging import configure_logging

SECONDS = float(os.environ["HANDLER_SECONDS"])


def pass_through(task: Task) -> Mapping[str, Any]:
    logging.getLogger("demo").info("Node executed")
    time.sleep(SECONDS)
    return {"main": task.inputs["main"]}


if __name__ == "__main__":
    configure_logging()
    handlers = {**BUILTIN_HANDLERS, ("core.pass_through", 1): Handler(pass_through, True)}
    asyncio.run(run_until_signal(EngineSettings(), handlers))
