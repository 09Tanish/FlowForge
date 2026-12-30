"""The engine as a process that ends itself with SIGKILL at a chosen point, if there is one.

python engine_process.py POINT NODE LOG. The product has no such hooks: this file replaces parts of
the worker from outside. Every execution of a node that passes its input through adds the name of
the worker to the log. HANDLER_SECONDS says how long it takes, and WITHOUT_PASS_THROUGH makes this
a worker that can't execute the node. If its value is "older release", the process knows nothing of
such a node, so it can't read a workflow that has one. With NOT_REPEATABLE, the contract of the node
says that it must not be repeated. With FREEZE, the process doesn't end at the
point but stands still there, once, until it gets SIGCONT. With
WITH_TEST_NODES, it also knows the nodes of nodes.py. CACHED_STEPS is the size of its caches.
"""

import asyncio
import os
import signal
import sys
import time
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

from nodes import TYPES, Outside
from sqlalchemy import Engine, event

from flowforge_core.builtin import BUILTIN_TYPES
from flowforge_core.contracts import NodeRegistry
from flowforge_core.planning import StepRetryScheduled, StepStarted, StepSucceeded
from flowforge_engine import storage, stream, worker
from flowforge_engine.config import EngineSettings
from flowforge_engine.handlers import BUILTIN_HANDLERS, Handlers, Task
from flowforge_engine.main import run_until_signal
from flowforge_shared import runs
from flowforge_shared.logging import configure_logging

PASS_THROUGH = ("core.pass_through", 1)


def die() -> None:
    if "FREEZE" not in os.environ:
        os.kill(os.getpid(), signal.SIGKILL)
    elif os.environ["FREEZE"] != "over":
        os.environ["FREEZE"] = "over"
        os.kill(os.getpid(), signal.SIGSTOP)


def logged(log: Path, *, die_during: bool = False, seconds: float = 0) -> Handlers:
    """The built-in handlers, but passing through is slow, leaves a trace or ends the process."""

    def run(task: Task) -> Mapping[str, Any]:
        with log.open("a") as file:
            file.write(f"{os.environ.get('ENGINE_WORKER_NAME', 'engine')}\n")
        time.sleep(seconds)
        if die_during:
            die()
        return {"main": task.inputs["main"]}

    name = os.environ.get("ENGINE_WORKER_NAME", "engine")
    known = dict(BUILTIN_HANDLERS)
    if "WITH_TEST_NODES" in os.environ:
        known |= Outside(log.with_name("outside")).handlers(name)
    if "WITHOUT_PASS_THROUGH" in os.environ:
        return {kind: handler for kind, handler in known.items() if kind != PASS_THROUGH}
    return {**known, PASS_THROUGH: run}


def die_at(point: str, node: str) -> None:
    save, handle = runs.save_event, worker.Worker._handle
    keep = storage.Storage.keep
    acknowledge_really = stream.TaskStream.acknowledge
    kinds: dict[str, type[StepStarted | StepSucceeded | StepRetryScheduled]] = {
        "before claim": StepStarted,
        "before result": StepSucceeded,
        "before retry": StepRetryScheduled,
    }
    after = {"after result": "succeeded", "after retry": "waiting"}

    async def save_event(session: Any, plan: Any, saved: Any, happened: Any, **data: Any) -> Any:
        result = await save(session, plan, saved, happened, **data)
        if point in kinds and isinstance(happened, kinds[point]) and happened.node == node:
            die()  # Everything is written, but not committed.
        return result

    def executed(_connection: Any, _cursor: Any, statement: str, *_: Any) -> None:
        if point == "while recording" and "SET dispatched_at = clock_timestamp" in statement:
            die()  # The same for the dispatcher.
        if point == "while waking" and "'step_retry_due'" in statement:
            die()  # And for the orchestrator, with up to 100 runs.

    async def handle_claim(self: worker.Worker, claim: worker.Claim) -> None:
        if point == "after claim" and claim.node == node:
            die()
        if point in ("before acknowledging", "after acknowledging") and claim.node == node:
            await asyncio.sleep(60)  # The process ends before that.
        await handle(self, claim)

    async def acknowledge(self: stream.TaskStream, delivery: stream.Delivery) -> int:
        is_target = delivery.message and delivery.message.node_id == node
        if point == "before acknowledging" and is_target:
            die()
        left = await acknowledge_really(self, delivery)
        if point == "after acknowledging" and is_target:
            die()
        return left

    def keep_state(self: storage.Storage, saved: Any) -> None:
        keep(self, saved)
        if point in after and saved.execution.steps[node].state == after[point]:
            die()

    event.listen(Engine, "after_cursor_execute", executed)
    vars(worker)["save_event"] = vars(runs)["save_event"] = save_event
    worker.Worker._handle = handle_claim  # type: ignore[method-assign]
    stream.TaskStream.acknowledge = acknowledge  # type: ignore[method-assign]
    storage.Storage.keep = keep_state  # type: ignore[method-assign]


if __name__ == "__main__":
    _, chosen, target, path = sys.argv
    configure_logging()
    known = {name: BUILTIN_TYPES.latest(name) for name in BUILTIN_TYPES.names}
    if "CACHED_STEPS" in os.environ:
        storage.Cache.__init__.__defaults__ = (int(os.environ["CACHED_STEPS"]),)
    if "WITH_TEST_NODES" in os.environ:
        known |= {kind.name: kind for kind in TYPES}
    if os.environ.get("WITHOUT_PASS_THROUGH") == "older release":
        del known[PASS_THROUGH[0]]
    if "NOT_REPEATABLE" in os.environ:
        known[PASS_THROUGH[0]] = replace(known[PASS_THROUGH[0]], repeatable=False)
    vars(storage)["BUILTIN_TYPES"] = NodeRegistry(known.values())
    die_at(chosen, target)
    seconds = {"slow": 60, "hang": 10**6}.get(chosen, float(os.environ.get("HANDLER_SECONDS", "0")))
    handlers = logged(Path(path), die_during=chosen == "during execution", seconds=seconds)
    asyncio.run(run_until_signal(EngineSettings(), handlers))
