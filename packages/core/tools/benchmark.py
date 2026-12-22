"""Measure the core on workflows of different sizes and shapes. See docs/benchmarks/phase-1b.md.

uv run python packages/core/tools/benchmark.py
"""

import gc
import platform
import time
import tracemalloc
from collections.abc import Callable
from statistics import median
from typing import Any

from flowforge_core.builtin import BUILTIN_TYPES
from flowforge_core.definition import WorkflowDefinition
from flowforge_core.graph import Graph, find_cycles, topological_order
from flowforge_core.json_values import parse_strictly
from flowforge_core.planning import (
    ExecutionPlan,
    StartRun,
    StepStarted,
    StepSucceeded,
    apply_event,
    initial_execution,
    plan_execution,
    recover,
)
from flowforge_core.states import RunState
from flowforge_core.validation import validate_workflow

SIZES = (10, 100, 1_000, 10_000)


def build(size: int, shape: str) -> dict[str, Any]:
    kinds = ["manual_start"]
    edges: list[tuple[int, str, int]] = []

    def add(kind: str, *sources: tuple[int, str]) -> int:
        kinds.append(kind)
        edges.extend((source, port, len(kinds) - 1) for source, port in sources)
        return len(kinds) - 1

    if shape == "wide":  # One start, everything else side by side, and one join.
        add("merge", *[(add("pass_through", (0, "main")), "main") for _ in range(size - 2)])
    elif shape == "branching":  # Conditions one after another, with two paths that join again.
        last = 0
        while size - len(kinds) >= 5:  # noqa: PLR2004
            condition = add("condition", (add("constant", (last, "main")), "main"))
            paths = [add("pass_through", (condition, port)) for port in ("true", "false")]
            last = add("merge", *[(path, "main") for path in paths])
    while len(kinds) < size:
        add("pass_through", (len(kinds) - 1, "main"))

    settings: dict[str, dict[str, Any]] = {
        "constant": {"value": {"total": 1}},
        "condition": {"field": "total", "operator": "exists"},
    }
    return {
        "schema_version": 1,
        "id": f"{shape}-{size}",
        "version": 1,
        "name": "Benchmark",
        "nodes": [
            {
                "id": f"n{index}",
                "type": f"core.{kind}",
                "type_version": 1,
                "name": kind,
                "settings": settings.get(kind, {}),
            }
            for index, kind in enumerate(kinds)
        ],
        "edges": [
            {"id": f"e{index}", "source": f"n{a}", "source_port": port, "target": f"n{b}"}
            for index, (a, port, b) in enumerate(edges)
        ],
    }


def run_all(plan: ExecutionPlan) -> int:
    """Play a whole run, with one worker. Return the number of events."""
    decision = apply_event(plan, initial_execution(plan), StartRun())
    pending, events = list(decision.ready), 1
    for node in pending:  # Grows while it is read.
        decision = apply_event(plan, decision.execution, StepStarted(node, 1))
        port = plan.contracts[node].outputs[0].name
        event = StepSucceeded(node, 1, frozenset({port}))
        decision = apply_event(plan, decision.execution, event)
        pending += decision.ready
        events += 2
    if decision.execution.run is not RunState.SUCCEEDED:
        raise RuntimeError("the benchmark run didn't finish")
    return events


def milliseconds(work: Callable[[], object], repeat: int) -> float:
    times = []
    for _ in range(repeat):
        gc.collect()
        start = time.perf_counter()
        work()
        times.append((time.perf_counter() - start) * 1000)
    return median(times)


def peak_mebibytes(work: Callable[[], object]) -> float:
    gc.collect()
    tracemalloc.start()
    kept = work()
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    del kept
    return peak / 2**20


def measure(shape: str, size: int) -> None:
    document = build(size, shape)
    definition = parse_strictly(WorkflowDefinition, document)
    if len(definition.nodes) != size or validate_workflow(definition, BUILTIN_TYPES).issues:
        raise RuntimeError("the benchmark built a wrong workflow")
    pairs = [(edge.source, edge.target) for edge in definition.edges]
    graph = Graph.build((node.id for node in definition.nodes), pairs)
    plan = plan_execution(definition, BUILTIN_TYPES)
    started = apply_event(plan, initial_execution(plan), StartRun()).execution
    events: list[int] = []

    def read_and_plan() -> object:
        return plan_execution(parse_strictly(WorkflowDefinition, document), BUILTIN_TYPES)

    repeat = 5 if size == SIZES[-1] else 15
    run = milliseconds(lambda: events.append(run_all(plan)), 1 if size == SIZES[-1] else 3)
    results = [
        milliseconds(lambda: parse_strictly(WorkflowDefinition, document), repeat),
        milliseconds(lambda: validate_workflow(definition, BUILTIN_TYPES), repeat),
        milliseconds(lambda: find_cycles(graph), repeat),
        milliseconds(lambda: topological_order(graph), repeat),
        milliseconds(lambda: plan_execution(definition, BUILTIN_TYPES), repeat),
        milliseconds(lambda: recover(plan, started), repeat),
        run,
        run / events[0],
        peak_mebibytes(read_and_plan),
    ]
    numbers = "".join(f"{value:>10.3f}" for value in results)
    print(f"{shape:<10}{size:>7}{len(pairs):>7}{numbers}")


def main() -> None:
    print(f"Python {platform.python_version()}, {platform.system()} {platform.machine()}")
    print("Milliseconds, and MiB for the peak memory of reading and planning")
    columns = ("read", "validate", "cycles", "order", "plan", "recover", "run", "event", "memory")
    print(f"{'shape':<10}{'nodes':>7}{'edges':>7}" + "".join(f"{name:>10}" for name in columns))
    for shape in ("linear", "wide", "branching"):
        for size in SIZES:
            measure(shape, size)


if __name__ == "__main__":
    main()
