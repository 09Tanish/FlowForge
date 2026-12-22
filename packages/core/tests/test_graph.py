import random
from itertools import pairwise

import pytest
from pydantic import BaseModel, ConfigDict

from flowforge_core.definition import Edge, Node, WorkflowDefinition
from flowforge_core.graph import NodeType, ProblemCode, execution_order, find_problems


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    limit: int = 1


STEP = NodeType("step", 1, Settings)
CHECK = NodeType("check", 1, Settings, outputs=frozenset({"yes", "no"}))
TYPES = {(t.name, t.version): t for t in (STEP, CHECK)}


def node(name: str, kind: str = "step", version: int = 1, **settings: object) -> Node:
    return Node.model_validate(
        {"id": name, "type": kind, "type_version": version, "name": name, "settings": settings}
    )


def graph(nodes: str, *edges: str) -> WorkflowDefinition:
    """graph("abc", "ab", "bc") connects a to b and b to c."""
    return WorkflowDefinition(
        schema_version=1,
        nodes=tuple(node(name) for name in nodes),
        edges=tuple(Edge(source=edge[0], target=edge[1]) for edge in edges),
    )


def codes(definition: WorkflowDefinition) -> list[ProblemCode]:
    return [problem.code for problem in find_problems(definition, TYPES)]


def test_accepts_branches_joins_and_separate_parts() -> None:
    assert codes(graph("abcdxy", "ab", "ac", "bd", "cd", "xy")) == []


def test_reports_every_problem_at_once_with_its_place() -> None:
    definition = WorkflowDefinition(
        schema_version=1,
        nodes=(
            node("a", limit="many", extra=1),
            node("a"),
            node("b", "missing"),
            node("c", version=2),
            node("d", "check"),
        ),
        edges=(
            Edge(source="d", target="a"),  # check has no "main" output
            Edge(source="d", source_port="yes", target="a", target_port="side"),
            Edge(source="d", source_port="yes", target="ghost"),
            Edge(source="d", source_port="no", target="d"),
            Edge(source="d", source_port="no", target="d"),
            Edge(source="b", source_port="anything", target="d"),  # b's type is already reported
        ),
    )
    problems = find_problems(definition, TYPES)
    assert [(p.code, p.nodes, p.edge) for p in problems] == [
        (ProblemCode.DUPLICATE_NODE, ("a",), None),
        (ProblemCode.INVALID_SETTING, ("a",), None),
        (ProblemCode.INVALID_SETTING, ("a",), None),
        (ProblemCode.UNKNOWN_TYPE, ("b",), None),
        (ProblemCode.UNKNOWN_TYPE, ("c",), None),
        (ProblemCode.UNKNOWN_PORT, ("d",), 0),
        (ProblemCode.UNKNOWN_PORT, ("a",), 1),
        (ProblemCode.UNKNOWN_NODE, ("ghost",), 2),
        (ProblemCode.DUPLICATE_EDGE, ("d", "d"), 4),
        (ProblemCode.CYCLE, ("d",), None),
    ]
    assert "limit: " in problems[1].message
    assert "many" not in problems[1].message


def test_an_empty_workflow_cannot_run() -> None:
    assert codes(graph("")) == [ProblemCode.NO_NODES]


def test_separate_loops_are_all_reported_in_the_direction_of_the_edges() -> None:
    problems = find_problems(graph("abcxyz", "ab", "bc", "ca", "xy", "yx", "cz"), TYPES)
    loops = [problem.nodes for problem in problems]
    assert [set(loop) for loop in loops] == [set("abc"), set("xy")]
    assert "".join(loops[0]) * 2 in "abcabcabc"


def test_order_depends_only_on_the_graph() -> None:
    assert execution_order(graph("dcba", "db", "da")) == ["c", "d", "a", "b"]
    assert execution_order(graph("abcd", "da", "db")) == ["c", "d", "a", "b"]


@pytest.mark.parametrize("seed", range(200))
def test_random_graphs_are_ordered_or_reported(seed: int) -> None:
    rng = random.Random(seed)  # noqa: S311
    names = "abcdefgh"[: rng.randint(1, 8)]
    pairs = {rng.choice(names) + rng.choice(names) for _ in range(rng.randint(0, 9))}
    definition = graph(names, *sorted(pairs))

    # Independent check: remove nodes without predecessors until none is left, or a loop remains.
    left, edges = set(names), set(pairs)
    while free := {n for n in left if not any(pair[1] == n for pair in edges)}:
        left -= free
        edges = {pair for pair in edges if pair[0] in left}

    if left:
        problems = find_problems(definition, TYPES)
        assert {problem.code for problem in problems} == {ProblemCode.CYCLE}
        for problem in problems:
            loop = [*problem.nodes, problem.nodes[0]]
            assert all(a + b in pairs for a, b in pairwise(loop))
    else:
        assert find_problems(definition, TYPES) == []
        position = {name: i for i, name in enumerate(execution_order(definition))}
        assert position.keys() == set(names)
        assert all(position[pair[0]] < position[pair[1]] for pair in pairs)
