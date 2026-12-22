"""Failures that no request or caller sees still have to be logged as safe JSON."""

import json
import subprocess
import sys

import pytest

SECRET = "planted-s3cret"

TASK = """
import asyncio

async def main():
    asyncio.get_running_loop().create_task(fail_later())
    await asyncio.sleep(0.01)

async def fail_later():
    fail()

asyncio.run(main())
"""

CALLBACK = """
import asyncio

async def main():
    asyncio.get_running_loop().call_soon(fail)
    await asyncio.sleep(0.01)

asyncio.run(main())
"""

THREAD = """
import threading

thread = threading.Thread(target=fail)
thread.start()
thread.join()
"""

DESTRUCTOR = """
class Resource:
    def __del__(self):
        fail()

Resource()
"""


@pytest.mark.parametrize(
    "background_work",
    [TASK, CALLBACK, THREAD, DESTRUCTOR],
    ids=["task", "callback", "thread", "destructor"],
)
def test_failed_background_work_is_logged_without_its_message(background_work: str) -> None:
    script = f"""
from flowforge_shared.logging import configure_logging

configure_logging()

def fail():
    raise RuntimeError("{SECRET}")
{background_work}"""
    result = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, timeout=30, check=True
    )
    output = result.stdout + result.stderr
    assert SECRET not in output
    (entry,) = [json.loads(line) for line in output.splitlines()]
    assert entry["level"] in {"ERROR", "CRITICAL"}
    assert entry["error"]["type"] == "RuntimeError"
