"""Measures the accepted core from before Phase 2C.1, today's with format 1, and with format 2.

All three take turns in one process, so that a busy machine slows down all of them.
docs/benchmarks/phase-2c1.md has the results. Each part takes about a minute, the last one less:

    uv run python packages/core/tests/compare_speed.py linear
    uv run python packages/core/tests/compare_speed.py wide
    uv run python packages/core/tests/compare_speed.py branching
    uv run python packages/core/tests/compare_speed.py decisions
"""

import gc
import importlib
import sys
import time
import tracemalloc
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from statistics import median
from typing import Any

sys.path.insert(0, str(Path(__file__).parents[1] / "tools"))

from benchmark import SIZES, build
from compatibility import Core, both

from flowforge_core import planning
from flowforge_core.definition import read_definition
from flowforge_core.failures import FailureCode
from flowforge_core.retries import why_not_retryable
from flowforge_core.states import RunState, StepState

NAMES = ("Before", "Format 1", "Format 2")
MOST_STEPS = 500  # Of a run that are played. Each event costs the same at the beginning and later.
NOON = datetime(2026, 1, 1, 12, tzinfo=UTC)
MAIN = frozenset({"main"})


def in_turn(works: list[Callable[[], object]], rounds: int, times: int = 1) -> list[float]:
    """The median time of each in microseconds."""
    results: list[list[float]] = [[] for _ in works]
    for number in range(rounds):
        order = list(enumerate(works))
        for place, work in order if number % 2 else reversed(order):
            gc.collect()
            gc.disable()
            start = time.perf_counter()
            for _ in range(times):
                work()
            results[place].append((time.perf_counter() - start) / times * 1e6)
            gc.enable()
    return [median(result) for result in results]


def peak_mebibytes(work: Callable[[], object]) -> float:
    gc.collect()
    tracemalloc.start()
    kept = work()
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    del kept
    return peak / 2**20


def play(core: Core, plan: Any) -> int:
    """Start and finish the first steps of a run. Return the number of events."""
    rules = core.planning
    decision = rules.apply_event(plan, rules.initial_execution(plan), rules.StartRun())
    pending, events = list(decision.ready), 1
    for node in pending:  # Grows while it is read.
        started = rules.apply_event(plan, decision.execution, rules.StepStarted(node, 1))
        port = plan.contracts[node].outputs[0].name
        done = rules.StepSucceeded(node, 1, frozenset({port}))
        decision = rules.apply_event(plan, started.execution, done)
        pending += decision.ready
        events += 2
        if events > 2 * MOST_STEPS:
            break
    return events


def compare(shape: str, size: int) -> list[tuple[str, list[float]]]:
    """Everything that existed before, for the three of them."""
    old, new = both()
    document = build(size, shape)
    latest: dict[str, Any] = build(size, shape) | {"schema_version": 2}
    latest["limits"] = {"deadline_seconds": 86_400}
    for node in latest["nodes"]:
        node["retry"] = {"max_retries": 3}
    readers: list[Callable[[], Any]] = [
        lambda: old.read(document),
        lambda: new.read(document),
        lambda: read_definition(latest),
    ]
    cores = (old, new, new)
    definitions = [read() for read in readers]

    def each(work: Callable[[Core, Any], object], values: list[Any]) -> list[Callable[[], object]]:
        return [
            lambda core=core, value=value: work(core, value)  # type: ignore[misc]
            for core, value in zip(cores, values, strict=True)
        ]

    def plan(core: Core, definition: Any) -> Any:
        return core.planning.plan_execution(definition, core.builtin_types)

    def write(core: Core, definition: Any) -> Any:
        return importlib.import_module(f"{core.package}.serialization").to_json(definition)

    plans = [plan(core, value) for core, value in zip(cores, definitions, strict=True)]
    states = [
        core.planning.apply_event(
            value, core.planning.initial_execution(value), core.planning.StartRun()
        ).execution
        for core, value in zip(cores, plans, strict=True)
    ]
    checks: list[Callable[[], object]] = [
        lambda core=core, state=state, value=value: core.planning.recover(value, state)  # type: ignore[misc]
        for core, state, value in zip(cores, states, plans, strict=True)
    ]
    rounds = 7 if size == SIZES[-1] else 21
    events = play(new, plans[1])
    whole = [
        lambda read=read, core=core: plan(core, read())
        for read, core in zip(readers, cores, strict=True)
    ]
    return [
        ("Read", in_turn(list(readers), rounds)),
        (
            "Validate",
            in_turn(
                each(
                    lambda core, value: core.modules["validation"].validate_workflow(
                        value, core.builtin_types
                    ),
                    definitions,
                ),
                rounds,
            ),
        ),
        ("Plan", in_turn(each(plan, definitions), rounds)),
        ("Write", in_turn(each(write, definitions), rounds)),
        ("Check a saved state", in_turn(checks, rounds)),
        ("One event", [value / events for value in in_turn(each(play, plans), rounds)]),
        ("Peak memory, MiB", [peak_mebibytes(work) for work in whole]),
    ]


def decide(size: int) -> list[tuple[str, float]]:
    """What only exists since Phase 2C.1. All steps but the first are side by side."""
    document: dict[str, Any] = build(size, "wide") | {"schema_version": 2}
    document["limits"] = {"deadline_seconds": 60}
    for node in document["nodes"]:
        node["retry"] = {"max_retries": 3}
    plan = planning.plan_execution(read_definition(document), both()[1].builtin_types)
    first, *side, last = plan.order
    steps = {node: planning.Step(StepState.WAITING, 1, retries=1) for node in side}
    steps[first] = planning.Step(StepState.SUCCEEDED, 1, MAIN)
    steps[last] = planning.Step()
    waiting = planning.recover(plan, planning.Execution(RunState.RUNNING, steps)).execution
    node = side[-1]
    due = planning.StepRetryDue(node, 1)
    ready = planning.apply_event(plan, waiting, due).execution
    running = planning.apply_event(plan, ready, planning.StepStarted(node, 2)).execution
    policy, later = plan.policies[node], NOON + timedelta(seconds=1)
    everyone, one = dict.fromkeys(side, NOON), {node: NOON}
    failed, retry = FailureCode.SERVICE_FAILED, planning.StepRetryScheduled(node, 2)

    def decide_failure() -> object:
        return planning.decide_failure(plan, running, node, failed, elapsed=1, chance=0.5)

    works: list[tuple[str, Callable[[], object]]] = [
        ("Classify a failure", lambda: why_not_retryable(policy, failed, repeatable=True)),
        ("Decide about a failure", decide_failure),
        ("Decide about a loss", lambda: planning.decide_loss(plan, running, node, max_losses=3)),
        ("Plan a retry (event)", lambda: planning.apply_event(plan, running, retry)),
        ("Wake one step", lambda: planning.wake(waiting, one, NOON)),
        ("Wake all steps together", lambda: planning.wake(waiting, everyone, NOON)),
        ("Wake: nothing is due", lambda: planning.wake(waiting, one, NOON - timedelta(seconds=1))),
        ("Deadline: not yet", lambda: planning.expire(waiting, later, NOON)),
        ("Deadline: end the run", lambda: planning.expire(waiting, NOON, NOON)),
        ("Count the attempts", lambda: planning.count_attempts(running.steps[node])),
    ]
    return [(name, in_turn([work], 21, 20 if size <= 1000 else 5)[0]) for name, work in works]


def row(*cells: object) -> None:
    print("| " + " | ".join(map(str, cells)) + " |")


def number(value: float) -> str:
    return f"{value:,.0f}" if value >= 100 else f"{value:.3g}"


def compare_all(shape: str) -> None:
    row("What, in µs", "Shape", "Nodes", *NAMES, "Format 1 / before", "Format 2 / format 1")
    row(*["---"] * 8)
    for size in SIZES:
        for name, (before, first, second) in compare(shape, size):
            ratios = f"{first / before:.2f}", f"{second / first:.2f}"
            row(name, shape, f"{size:,}", *map(number, (before, first, second)), *ratios)


def decide_all() -> None:
    tables = [decide(size) for size in SIZES]
    row("New, in µs", *(f"{size:,} nodes" for size in SIZES))
    row(*["---"] * 5)
    for results in zip(*tables, strict=True):
        row(results[0][0], *(number(value) for _, value in results))


if __name__ == "__main__":
    if sys.argv[1] == "decisions":
        decide_all()
    else:
        compare_all(sys.argv[1])
