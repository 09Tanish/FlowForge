from itertools import pairwise
from random import Random

import pytest
from hypothesis import given
from hypothesis import strategies as st

from flowforge_core.graph import (
    CyclicGraphError,
    Graph,
    find_cycles,
    parallel_groups,
    reachable_from,
    topological_order,
)


def graph(nodes: str, *pairs: str) -> Graph:
    """graph("abc", "ab") connects a to b and leaves c alone."""
    return Graph.build(nodes, [(pair[0], pair[1]) for pair in pairs])


@st.composite
def graphs(draw: st.DrawFn) -> Graph:
    nodes = "abcdefgh"[: draw(st.integers(0, 8))]
    if not nodes:
        return graph("")
    ends = st.sampled_from(nodes)
    return Graph.build(nodes, draw(st.lists(st.tuples(ends, ends), max_size=14)))


def paths(some: Graph) -> dict[str, set[str]]:
    """What can be reached from each node in at least one step, found the slow and obvious way."""
    reached = {node: set(some.successors[node]) for node in some.nodes}
    for _ in some.nodes:
        for node in some.nodes:
            reached[node] |= {far for near in reached[node] for far in reached[near]}
    return reached


def test_both_directions_are_known_and_parallel_connections_count_once() -> None:
    some = graph("abc", "ab", "ac", "ab", "cb")
    assert some.successors == {"a": ("b", "c"), "b": (), "c": ("b",)}
    assert some.predecessors == {"a": (), "b": ("a", "c"), "c": ("a",)}


@pytest.mark.parametrize(
    ("some", "groups"),
    [
        (graph(""), []),
        (graph("a"), ["a"]),
        (graph("abc", "ab", "bc"), ["a", "b", "c"]),
        (graph("abcd", "ab", "ac", "bd", "cd"), ["a", "bc", "d"]),
        (graph("abcd", "ab", "ac", "ad"), ["a", "bcd"]),
        (graph("abcd", "ad", "bd", "cd"), ["abc", "d"]),
        (graph("abxy", "ab", "xy"), ["ax", "by"]),
        (graph("abcd", "ab", "bc", "ad", "cd"), ["a", "b", "c", "d"]),
    ],
    ids=["empty", "single", "linear", "diamond", "fan-out", "fan-in", "disconnected", "shortcut"],
)
def test_groups(some: Graph, groups: list[str]) -> None:
    assert ["".join(group) for group in parallel_groups(some)] == groups


def test_independent_nodes_are_ordered_by_id() -> None:
    assert topological_order(graph("dcba", "da")) == ("b", "c", "d", "a")


def test_repeated_nodes_count_once() -> None:
    assert graph("aba").nodes == ("a", "b")


def test_of_two_equally_short_loops_the_first_by_id_is_reported() -> None:
    assert find_cycles(graph("abc", "ac", "ca", "ab", "ba")) == (("a", "b"),)


def test_a_cycle_has_no_order() -> None:
    with pytest.raises(CyclicGraphError):
        topological_order(graph("abc", "ab", "bc", "cb"))


def test_each_tangle_is_reported_once_with_a_shortest_loop() -> None:
    some = graph("abcdxyz", "ab", "bc", "cd", "da", "ca", "xy", "yx", "zz", "dx")
    assert find_cycles(some) == (("a", "b", "c"), ("x", "y"), ("z",))


@pytest.mark.parametrize("closed", [False, True])
def test_very_deep_graphs_need_no_recursion(closed: bool) -> None:
    names = [f"{number:06}" for number in range(100_000)]
    pairs = list(pairwise(names)) + [(names[-1], names[0])] * closed
    some = Graph.build(reversed(names), pairs)
    assert len(reachable_from(some, names[:1])) == len(names)
    if closed:
        assert find_cycles(some) == (tuple(names),)
    else:
        assert topological_order(some) == tuple(names)
        assert len(parallel_groups(some)) == len(names)
        assert find_cycles(some) == ()


@given(graphs())
def test_a_graph_is_ordered_or_has_cycles(some: Graph) -> None:
    reached = paths(some)
    looping = {node for node in some.nodes if node in reached[node]}
    cycles = find_cycles(some)
    assert bool(cycles) == bool(looping)

    # One real loop for each group of nodes that reach each other.
    tangles = {frozenset(n for n in reached[node] if node in reached[n]) for node in looping}
    assert len(cycles) == len(tangles)
    for cycle in cycles:
        assert any(set(cycle) <= tangle and min(tangle) == cycle[0] for tangle in tangles)
        assert all(
            b in some.successors[a] for a, b in zip(cycle, (*cycle[1:], cycle[0]), strict=True)
        )

    if looping:
        with pytest.raises(CyclicGraphError):
            topological_order(some)
        return
    order = topological_order(some)
    assert sorted(order) == sorted(some.nodes)
    assert all(order.index(a) < order.index(b) for a in some.nodes for b in some.successors[a])

    groups = parallel_groups(some)
    assert sorted(node for group in groups for node in group) == sorted(some.nodes)
    level = {node: index for index, group in enumerate(groups) for node in group}
    for node in some.nodes:
        assert level[node] == max((level[n] + 1 for n in some.predecessors[node]), default=0)


@given(graphs(), st.data())
def test_reachability(some: Graph, data: st.DataObject) -> None:
    starts = data.draw(st.sets(st.sampled_from(some.nodes))) if some.nodes else set()
    reached = paths(some)
    assert reachable_from(some, starts) == starts.union(*(reached[start] for start in starts))


@given(graphs(), st.randoms())
def test_the_order_of_the_input_does_not_matter(some: Graph, random: Random) -> None:
    nodes = list(some.nodes)
    pairs = [(a, b) for a in nodes for b in some.successors[a]]
    random.shuffle(nodes)
    random.shuffle(pairs)
    other = Graph.build(nodes, pairs)
    assert find_cycles(other) == find_cycles(some)
    if not find_cycles(some):
        assert topological_order(other) == topological_order(some)
        assert parallel_groups(other) == parallel_groups(some)
