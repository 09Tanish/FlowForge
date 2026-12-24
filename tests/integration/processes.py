"""Starts the engine as processes that a test can kill, freeze and stop."""

import asyncio
import json
import signal
import sys
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from conftest import Stack

PROCESS = Path(__file__).with_name("engine_process.py")
STARTED: list[asyncio.subprocess.Process] = []  # The log fixture ends those that remain.


def executions_in(log: Path) -> int:
    return len(log.read_text().splitlines())


async def start_process(
    stack: "Stack", log: Path, point: str, name: str = "s00001", **settings: str
) -> asyncio.subprocess.Process:
    return await _launch(stack, (point, name, str(log)), settings)


async def _launch(
    stack: "Stack", arguments: tuple[str, ...], settings: dict[str, str], output: Path | None = None
) -> asyncio.subprocess.Process:
    environment = {
        **stack.environment,
        "POSTGRES_DB": "engine_test",
        "ENGINE_POLL_SECONDS": "0.02",
        "ENGINE_LEASE_SECONDS": "1",
        "ENGINE_RECONCILE_SECONDS": "1",
        "ENGINE_REDELIVERY_SECONDS": "0.5",
        "ENGINE_HEARTBEAT_SECONDS": "0.2",
        "ENGINE_LEADER_SECONDS": "1",
        **settings,
    }
    command = (sys.executable, str(PROCESS), *arguments)
    if output is None:
        process = await asyncio.create_subprocess_exec(*command, env=environment)
    else:
        with output.open("w") as file:
            process = await asyncio.create_subprocess_exec(*command, env=environment, stdout=file)
    STARTED.append(process)
    return process


@dataclass(frozen=True)
class Member:
    """One process of a cluster."""

    name: str
    process: asyncio.subprocess.Process
    output: Path

    @property
    def entries(self) -> list[dict[str, Any]]:
        """What it has logged so far. The last line may be incomplete."""
        *lines, _ = self.output.read_text().split("\n")
        return [json.loads(line) for line in lines]

    def said(self, message: str) -> int:
        return sum(entry["message"] == message for entry in self.entries)

    async def until(self, message: str, times: int = 1, seconds: float = 20) -> None:
        await eventually(lambda: self.said(message) >= times, seconds)

    @property
    def last(self) -> dict[str, Any]:
        """The entry that it writes when it stops, with its numbers."""
        (entry,) = (entry for entry in self.entries if entry["message"] == "Engine stopped")
        return entry

    async def kill(self) -> None:
        self.process.kill()
        assert await self.process.wait() == -signal.SIGKILL

    async def stop(self, seconds: float = 15) -> int:
        self.process.terminate()
        return await asyncio.wait_for(self.process.wait(), seconds)

    def freeze(self) -> None:
        self.process.send_signal(signal.SIGSTOP)

    def thaw(self) -> None:
        self.process.send_signal(signal.SIGCONT)

    @property
    def is_frozen(self) -> bool:
        return "State:\tT" in Path(f"/proc/{self.process.pid}/status").read_text()


async def eventually(condition: Callable[[], bool], seconds: float = 20) -> None:
    async with asyncio.timeout(seconds):
        while not condition():  # noqa: ASYNC110 - it is in another process
            await asyncio.sleep(0.02)


class Cluster:
    """Orchestrators and workers, each as a process of its own."""

    def __init__(self, stack: "Stack", log: Path) -> None:
        self._stack = stack
        self._log = log

    async def orchestrator(
        self, name: str = "orchestrator", point: str = "none", **settings: str
    ) -> Member:
        return await self._start("orchestrator", name, point, "", settings)

    async def worker(
        self, name: str, point: str = "none", node: str = "", **settings: str
    ) -> Member:
        return await self._start("worker", name, point, node, settings)

    async def workers(self, number: int, **settings: str) -> list[Member]:
        names = [f"worker-{i}" for i in range(number)]
        return list(await asyncio.gather(*(self.worker(name, **settings) for name in names)))

    async def _start(
        self, role: str, name: str, point: str, node: str, settings: dict[str, str]
    ) -> Member:
        output = self._log.with_name(f"{name}.jsonl")
        settings = {"ENGINE_ROLE": role, "ENGINE_WORKER_NAME": name, **settings}
        arguments = (point, node, str(self._log))
        process = await _launch(self._stack, arguments, settings, output)
        member = Member(name, process, output)
        await member.until("Engine started")
        return member

    @property
    def executions(self) -> Counter[str]:
        """How often each worker has executed a node that passes its input through."""
        return Counter(self._log.read_text().split())
