"""An engine process that also writes down where its time goes: PROFILE_FILE names the result.

It changes nothing about what the engine does. tests/benchmarks/profiling.py starts it and adds the
results of all processes.
"""

import asyncio
import json
import os
import time
from collections import defaultdict
from contextvars import ContextVar
from typing import Any

from sqlalchemy import event
from sqlalchemy.engine import Engine

from flowforge_engine import __main__ as program
from flowforge_engine.dispatcher import Dispatcher
from flowforge_engine.orchestrator import Orchestrator
from flowforge_engine.stream import TaskStream
from flowforge_engine.worker import Worker
from flowforge_shared import runs

times: defaultdict[str, list[float]] = defaultdict(list)
statements: defaultdict[str, int] = defaultdict(int)
kind: ContextVar[str] = ContextVar("kind", default="other")


def timed(owner: Any, name: str, label: str) -> None:
    original = getattr(owner, name)

    async def measured(*args: Any, **kwargs: Any) -> Any:
        token = kind.set(label)
        begun = time.perf_counter()
        try:
            return await original(*args, **kwargs)
        finally:
            times[label].append(time.perf_counter() - begun)
            kind.reset(token)

    setattr(owner, name, measured)


def inner(owner: Any, name: str, label: str) -> None:
    """Part of something that is measured already."""
    original = getattr(owner, name)
    if asyncio.iscoroutinefunction(original):

        async def waited(*args: Any, **kwargs: Any) -> Any:
            begun = time.perf_counter()
            try:
                return await original(*args, **kwargs)
            finally:
                times[label].append(time.perf_counter() - begun)

        setattr(owner, name, waited)
    else:

        def called(*args: Any, **kwargs: Any) -> Any:
            begun = time.perf_counter()
            try:
                return original(*args, **kwargs)
            finally:
                times[label].append(time.perf_counter() - begun)

        setattr(owner, name, called)


@event.listens_for(Engine, "before_cursor_execute")
def before(connection: Any, _cursor: Any, statement: str, *_: Any) -> None:
    connection.info["begun"] = time.perf_counter()
    statements[kind.get()] += 1
    statements["all"] += 1


@event.listens_for(Engine, "after_cursor_execute")
def after(connection: Any, _cursor: Any, statement: str, *_: Any) -> None:
    now = time.perf_counter()
    took = now - connection.info["begun"]
    times["a statement"].append(took)
    if kind.get() in ("claim", "result") and (
        "FOR UPDATE" in statement or "claimed_at" in statement
    ):
        times[f"{kind.get()}: statement that locks"].append(took)
        connection.info["locked"] = (kind.get(), now)


@event.listens_for(Engine, "commit")
def commit(connection: Any) -> None:
    connection.info["committing"] = time.perf_counter()


@event.listens_for(Engine, "checkin")
def checkin(_connection: Any, record: Any) -> None:
    locked = record.info.pop("locked", None)
    if locked:
        times[f"{locked[0]}: lock held"].append(time.perf_counter() - locked[1])


timed(Worker, "claim", "claim")
timed(Worker, "record", "result")
timed(Worker, "load_inputs", "inputs")
timed(Dispatcher, "find", "find")
timed(Dispatcher, "record", "record sending")
timed(Orchestrator, "work", "orchestrate")
timed(TaskStream, "submit", "redis: send")
timed(TaskStream, "acknowledge", "redis: acknowledge")
inner(runs, "load_execution", "state loaded completely")
inner(runs, "apply_event", "core decides")
if hasattr(runs, "_catch_up"):
    inner(runs, "_catch_up", "state caught up")

try:
    program.main()
finally:
    with open(os.environ["PROFILE_FILE"], "w") as file:
        json.dump({"times": times, "statements": statements, "cpu": time.process_time()}, file)
