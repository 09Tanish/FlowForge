"""Starts the engine as a process that a test can kill."""

import asyncio
import sys
from pathlib import Path

from conftest import ROOT, STARTED, Stack

PROCESS = ROOT / "tests" / "integration" / "engine_process.py"


def executions_in(log: Path) -> int:
    return len(log.read_text().splitlines())


async def start_process(
    stack: Stack, log: Path, point: str, name: str = "s00001", **settings: str
) -> asyncio.subprocess.Process:
    environment = {
        **stack.environment,
        "POSTGRES_DB": "engine_test",
        "ENGINE_POLL_SECONDS": "0.02",
        "ENGINE_LEASE_SECONDS": "1",
        "ENGINE_RECONCILE_SECONDS": "1",
        "ENGINE_REDELIVERY_SECONDS": "0.5",
        **settings,
    }
    process = await asyncio.create_subprocess_exec(
        sys.executable, str(PROCESS), point, name, str(log), env=environment
    )
    STARTED.append(process)
    return process
