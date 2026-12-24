"""The engine, but passing something through takes HANDLER_SECONDS. For scaling.py."""

import asyncio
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
    time.sleep(SECONDS)
    return {"main": task.inputs["main"]}


if __name__ == "__main__":
    configure_logging()
    slower = {("core.pass_through", 1): Handler(pass_through, True)} if SECONDS else {}
    asyncio.run(run_until_signal(EngineSettings(), {**BUILTIN_HANDLERS, **slower}))
