import random
from collections.abc import Mapping

import pytest

from flowforge_core.definition import Edge, Node, WorkflowDefinition
from flowforge_core.run import (
    RUN_TRANSITIONS,
    STEP_TRANSITIONS,
    RunState,
    Step,
    StepState,
    decide,
    gather_inputs,
)

PENDING, READY, RUNNING = StepState.PENDING, StepState.READY, StepState.RUNNING
SUCCEEDED, FAILED = StepState.SUCCEEDED, StepState.FAILED
SKIPPED, CANCELLED = StepState.SKIPPED, StepState.CANCELLED
DONE = Step(SUCCEEDED, {"main": "data"})


def workflow(nodes: str, *edges: str) -> WorkflowDefinition:
    """ "ab" connects a to b by "main". "a.yes b" starts from another port."""
    parsed = []
    for edge in edges:
        source, _, target = edge.partition(" ") if " " in edge else (edge[0], "", edge[1])
        name, _, port = source.partition(".")
        parsed.append(Edge(source=name, source_port=port or "main", target=target))
    return WorkflowDefinition(
        schema_version=1,
        nodes=tuple(Node(id=n, type="t", type_version=1, name=n) for n in nodes),
        edges=tuple(parsed),
    )


def steps(**states: Step | StepState) -> dict[str, Step]:
    return {n: s if isinstance(s, Step) else Step(s) for n, s in states.items()}


def test_every_state_has_transitions_and_can_reach_an_end() -> None:
    tables: list[Mapping[str, frozenset[str]]] = [RUN_TRANSITIONS, STEP_TRANSITIONS]  # type: ignore[list-item]
    for table in tables:
        assert {target for targets in table.values() for target in targets} < table.keys()
        ends = {state for state, targets in table.items() if not targets}
        assert all(targets & ends for state, targets in table.items() if state not in ends)
    assert RUN_TRANSITIONS.keys() == set(RunState)
    assert STEP_TRANSITIONS.keys() == set(StepState)


def test_a_run_starts_with_the_nodes_that_wait_for_nothing() -> None:
    decision = decide(workflow("abc", "ab"), steps(a=PENDING, b=PENDING, c=PENDING))
    assert decision.changes == {"a": READY, "c": READY}
    assert decision.run is RunState.RUNNING


@pytest.mark.parametrize("unfinished", [PENDING, READY, RUNNING])
def test_a_join_waits_for_every_branch(unfinished: StepState) -> None:
    join = workflow("abc", "ac", "bc")
    assert "c" not in decide(join, steps(a=DONE, b=unfinished, c=PENDING)).changes
    assert decide(join, steps(a=DONE, b=DONE, c=PENDING)).changes == {"c": READY}


def test_a_branch_that_is_not_taken_is_skipped_to_its_end_and_the_join_still_runs() -> None:
    branches = workflow("abcde", "a.yes b", "a.no c", "cd", "be", "de")
    now = steps(a=Step(SUCCEEDED, {"yes": 1}), b=PENDING, c=PENDING, d=PENDING, e=PENDING)
    assert decide(branches, now).changes == {"b": READY, "c": SKIPPED, "d": SKIPPED}
    later = steps(a=Step(SUCCEEDED, {"yes": 1}), b=DONE, c=SKIPPED, d=SKIPPED, e=PENDING)
    assert decide(branches, later).changes == {"e": READY}


def test_a_step_without_output_ends_its_path() -> None:
    decision = decide(workflow("ab", "ab"), steps(a=Step(SUCCEEDED, {}), b=PENDING))
    assert decision.changes == {"b": SKIPPED}
    assert decision.run is RunState.SUCCEEDED


def test_null_is_data() -> None:
    now = steps(a=Step(SUCCEEDED, {"main": None}), b=PENDING)
    assert decide(workflow("ab", "ab"), now).changes == {"b": READY}
    assert gather_inputs(workflow("ab", "ab"), now, "b") == {"main": [None]}


def test_a_failure_cancels_what_has_not_started_and_waits_for_what_is_running() -> None:
    parallel = workflow("abcd", "ad")
    now = steps(a=FAILED, b=RUNNING, c=READY, d=PENDING)
    decision = decide(parallel, now)
    assert decision.changes == {"c": CANCELLED, "d": CANCELLED}
    assert decision.run is RunState.RUNNING
    ended = steps(a=FAILED, b=DONE, c=CANCELLED, d=CANCELLED)
    assert decide(parallel, ended).run is RunState.FAILED


def test_a_step_that_lost_its_worker_is_not_repeated_after_a_failure() -> None:
    assert decide(workflow("ab"), steps(a=FAILED, b=READY)).changes == {"b": CANCELLED}


def test_a_cancelled_run_stays_cancelled() -> None:
    assert decide(workflow("ab"), steps(a=DONE, b=CANCELLED)).run is RunState.CANCELLED


def test_inputs_follow_the_order_of_the_edges_and_leave_out_unused_paths() -> None:
    definition = workflow("abcd", "bd", "ad", "c.no d")
    now = steps(
        a=Step(SUCCEEDED, {"main": "A"}),
        b=Step(SUCCEEDED, {"main": "B"}),
        c=Step(SUCCEEDED, {"yes": "C"}),
        d=READY,
    )
    assert gather_inputs(definition, now, "d") == {"main": ["B", "A"]}
    assert gather_inputs(definition, now, "a") == {}


def finish(
    definition: WorkflowDefinition,
    outcomes: Mapping[str, Step],
    order: random.Random,
    failing: bool,
) -> tuple[RunState, dict[str, Step]]:
    """Execute a run with several workers that finish in a random order and sometimes vanish."""
    current = {node.id: Step(PENDING) for node in definition.nodes}

    def change(node: str, step: Step) -> None:
        assert step.state in STEP_TRANSITIONS[current[node].state]
        current[node] = step

    for _ in range(1000):
        decision = decide(definition, current)
        for node, state in decision.changes.items():
            change(node, Step(state))
        # Asking again, as after a crash, must change nothing.
        assert decide(definition, current) == type(decision)(decision.run, {})
        active = sorted(n for n, s in current.items() if s.state in (READY, RUNNING))
        if decision.run is not RunState.RUNNING:
            assert not active
            return decision.run, current
        node = order.choice(active)
        if current[node].state is READY:
            for edge in definition.edges:  # Nothing may start before what it depends on.
                if edge.target == node:
                    assert not STEP_TRANSITIONS[current[edge.source].state]
            change(node, Step(RUNNING))
        elif order.random() < 0.2:
            change(node, Step(READY))
        else:
            change(node, Step(FAILED) if failing and order.random() < 0.2 else outcomes[node])
    raise AssertionError("the run never ended")


@pytest.mark.parametrize("seed", range(200))
def test_random_runs_end_the_same_way_in_any_order(seed: int) -> None:
    rng = random.Random(seed)  # noqa: S311
    names = "abcdefgh"[: rng.randint(1, 8)]
    possible = [f"{a}.{p} {b}" for i, a in enumerate(names) for b in names[i + 1 :] for p in "xy"]
    definition = workflow(names, *rng.sample(possible, min(len(possible), rng.randint(0, 12))))
    outcomes = {n: Step(SUCCEEDED, {port: n for port in "xy" if rng.random() < 0.6}) for n in names}

    # Independent rule: names are in order, and a node runs if something reached it.
    expected: dict[str, Step] = {}
    for name in names:
        edges = [e for e in definition.edges if e.target == name]
        reached = any(e.source_port in (expected[e.source].outputs or {}) for e in edges)
        expected[name] = outcomes[name] if reached or not edges else Step(SKIPPED)

    for _ in range(3):
        assert finish(definition, outcomes, rng, failing=False) == (RunState.SUCCEEDED, expected)
    state, ended = finish(definition, outcomes, rng, failing=True)
    has_failure = any(step.state is FAILED for step in ended.values())
    assert state is (RunState.FAILED if has_failure else RunState.SUCCEEDED)
