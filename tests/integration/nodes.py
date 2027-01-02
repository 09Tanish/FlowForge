"""Nodes that exist only in tests, because the built-in ones can't fail temporarily.

They do what their settings say, and leave a line outside FlowForge for every start. So a test can
count what really happened, whatever FlowForge believes.
"""

import os
import signal
import time
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from flowforge_core.contracts import NodeSettings, NodeType
from flowforge_core.failures import FailureCode, NodeError
from flowforge_engine.handlers import Handlers, Task

SERVICE = frozenset(
    {
        FailureCode.DEPENDENCY_UNAVAILABLE,
        FailureCode.RATE_LIMITED,
        FailureCode.SERVICE_FAILED,
        FailureCode.AUTHENTICATION_FAILED,
    }
)


class Script(NodeSettings):
    """What each start does, in this order. All later ones succeed."""

    starts: tuple[str, ...] = ()  # A failure code, or "die", "hang", "break" or "succeed".
    seconds: float = 0  # Before anything else.


class Seconds(NodeSettings):
    seconds: float = 0


# Leaves no line, for tests with very many steps that take time.
WAIT = NodeType("test.wait", 1, "Waits", settings=Seconds, repeatable=True)
TYPES = (
    WAIT,
    NodeType("test.call", 1, "Reads", settings=Script, repeatable=True, failures=SERVICE),
    NodeType("test.charge", 1, "Has effects", settings=Script, failures=SERVICE),
)


@dataclass(frozen=True)
class Outside:
    """A file for several processes, with a line for each start: who, and which operation."""

    path: Path

    @property
    def starts(self) -> Counter[str]:
        """How often each operation began."""
        return Counter(line.split()[1] for line in self._lines())

    @property
    def workers(self) -> Counter[str]:
        return Counter(line.split()[0] for line in self._lines())

    def of(self, run_id: str, node: str) -> int:
        return self.starts[f"{run_id}/{node}"]

    def _lines(self) -> list[str]:
        if not self.path.exists():
            return []
        *lines, _ = self.path.read_text().split("\n")  # Another process may be writing the last.
        return lines

    def handlers(self, worker: str = "here") -> Handlers:
        def run(task: Task) -> Mapping[str, Any]:
            with self.path.open("a") as file:
                file.write(f"{worker} {task.operation}\n")
            number = self.starts[task.operation]
            script: Script = task.settings
            time.sleep(script.seconds)
            what = script.starts[number - 1] if number <= len(script.starts) else "succeed"
            if what == "die":
                os.kill(os.getpid(), signal.SIGKILL)
            if what == "hang":
                time.sleep(10**6)
            if what == "break":
                raise RuntimeError("private")
            if what != "succeed":
                raise NodeError(FailureCode(what), "The service said no.")
            return {"main": {"start": number}}

        def wait(task: Task) -> Mapping[str, Any]:
            time.sleep(task.settings.seconds)
            return {"main": None}

        return {(k.name, k.version): wait if k is WAIT else run for k in TYPES}


def call(
    name: str, *starts: str, kind: str = "call", seconds: float = 0, **retry: Any
) -> dict[str, Any]:
    """A node of a workflow, with a policy if there is any field for it."""
    settings: dict[str, Any] = {"starts": list(starts), "seconds": seconds}
    described = {"id": name, "type": f"test.{kind}", "type_version": 1, "name": name}
    return described | {"settings": settings} | ({"retry": retry} if retry else {})
