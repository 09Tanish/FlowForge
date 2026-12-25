"""The orchestrator, which also notes when its statements about ended leases began and ended.

For recovery.py. Nothing of the product changes: this only listens to SQLAlchemy and to the reports
of the engine. WATCH_FILE gets one line for each transaction that looked for a lost attempt.
"""

import asyncio
import atexit
import json
import os
import time
from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType
from typing import Any

from sqlalchemy import Engine, event

from flowforge_engine.config import EngineSettings
from flowforge_engine.main import run_until_signal
from flowforge_engine.monitoring import Happened, Monitor
from flowforge_shared.logging import configure_logging

EXPIRED = "lease_expires_at <"


def watch(path: Path) -> None:
    begun: dict[int, dict[str, Any]] = {}
    ended: list[dict[str, Any]] = []  # The last one, which may still get the attempts it gave up.
    report = Monitor.report

    def on_begin(connection: Any) -> None:
        begun[id(connection)] = {"begin": time.time(), "statements": [], "lost": []}

    def before(connection: Any, *_: Any) -> None:
        begun[id(connection)]["at"] = time.time()

    def after(connection: Any, cursor: Any, statement: str, *_: Any) -> None:
        locks = "FOR UPDATE" in statement
        if EXPIRED not in statement and not (locks and "FROM runs" in statement):
            return
        kind = ("skip" if "SKIP LOCKED" in statement else "lock") if locks else "look"
        kind += " run" if "FROM runs" in statement else " attempt"
        found = [kind, begun[id(connection)]["at"], time.time(), cursor.rowcount]
        begun[id(connection)]["statements"].append(found)
        if EXPIRED in statement:
            begun[id(connection)]["recovers"] = True

    def finish(connection: Any, ending: str) -> None:
        transaction = begun.pop(id(connection), {})
        if transaction.pop("recovers", False):
            transaction.pop("at")
            write()
            ended.append(transaction | {ending: time.time()})

    def write() -> None:
        with path.open("a") as file:
            while ended:
                file.write(json.dumps(ended.pop()) + "\n")

    def on_report(
        self: Monitor,
        what: Happened,
        reason: str = "",
        about: Mapping[str, object] = MappingProxyType({}),
        **more: Any,
    ) -> None:
        if what is Happened.ATTEMPT_LOST:
            ended[0]["lost"].append([str(about["run_id"]), about["node_id"], about["attempt"]])
        report(self, what, reason, about, **more)

    event.listen(Engine, "begin", on_begin)
    event.listen(Engine, "before_cursor_execute", before)
    event.listen(Engine, "after_cursor_execute", after)
    event.listen(Engine, "commit", lambda connection: finish(connection, "commit"))
    event.listen(Engine, "rollback", lambda connection: finish(connection, "rollback"))
    Monitor.report = on_report  # type: ignore[method-assign]
    atexit.register(write)


if __name__ == "__main__":
    settings = EngineSettings()
    configure_logging(settings.log_level)
    watch(Path(os.environ["WATCH_FILE"]))
    asyncio.run(run_until_signal(settings))
