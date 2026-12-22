"""Graph algorithms on node IDs. They know nothing about workflows, and none of them recurses."""

from collections import deque
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from heapq import heapify, heappop, heappush
from types import MappingProxyType


class CyclicGraphError(ValueError):
    """The graph has a loop, so there is no order."""


@dataclass(frozen=True)
class Graph:
    """Both directions of every connection. Parallel connections count once."""

    nodes: tuple[str, ...]
    successors: Mapping[str, tuple[str, ...]]
    predecessors: Mapping[str, tuple[str, ...]]

    @classmethod
    def build(cls, nodes: Iterable[str], connections: Iterable[tuple[str, str]]) -> "Graph":
        """Every connection has to use known nodes. O(V + E)."""
        nodes = tuple(dict.fromkeys(nodes))
        successors: dict[str, dict[str, None]] = {node: {} for node in nodes}
        predecessors: dict[str, dict[str, None]] = {node: {} for node in nodes}
        for source, target in connections:
            successors[source][target] = None
            predecessors[target][source] = None
        return cls(
            nodes,
            MappingProxyType({node: tuple(found) for node, found in successors.items()}),
            MappingProxyType({node: tuple(found) for node, found in predecessors.items()}),
        )


def topological_order(graph: Graph) -> tuple[str, ...]:
    """Order nodes after everything they depend on, and otherwise by ID.

    O(V + E), plus O(V log V) for the order among independent nodes.
    """
    waiting = {node: len(graph.predecessors[node]) for node in graph.nodes}
    ready = [node for node, count in waiting.items() if count == 0]
    heapify(ready)
    order = []
    while ready:
        node = heappop(ready)
        order.append(node)
        for successor in graph.successors[node]:
            waiting[successor] -= 1
            if waiting[successor] == 0:
                heappush(ready, successor)
    if len(order) != len(graph.nodes):
        raise CyclicGraphError
    return tuple(order)


def parallel_groups(graph: Graph) -> tuple[tuple[str, ...], ...]:
    """Group nodes by the longest path that leads to them. O(V + E), plus sorting.

    Nodes of one group don't depend on each other. This describes the shape of a workflow. The
    engine doesn't wait for a whole group: each step starts as soon as its own inputs allow it.
    """
    level: dict[str, int] = {}
    groups: list[list[str]] = []
    for node in topological_order(graph):
        level[node] = max((level[before] + 1 for before in graph.predecessors[node]), default=0)
        if level[node] == len(groups):
            groups.append([])
        groups[level[node]].append(node)
    return tuple(tuple(sorted(group)) for group in groups)


def reachable_from(graph: Graph, starts: Iterable[str]) -> frozenset[str]:
    """Find the starts and everything after them. O(V + E)."""
    found = set(starts)
    pending = list(found)
    while pending:
        for successor in graph.successors[pending.pop()]:
            if successor not in found:
                found.add(successor)
                pending.append(successor)
    return frozenset(found)


def find_cycles(graph: Graph) -> tuple[tuple[str, ...], ...]:
    """Return one shortest loop for each group of nodes that are tangled in loops.

    Loops that share nodes belong to one group. Each loop starts at the smallest ID of its group and
    follows the connections. O(V + E), plus sorting.
    """
    cycles = []
    for group in _strongly_connected_groups(graph):
        members = set(group)
        start = min(group)
        if len(group) > 1 or start in graph.successors[start]:
            cycles.append(_shortest_cycle(graph, start, members))
    return tuple(sorted(cycles))


def _shortest_cycle(graph: Graph, start: str, members: Collection[str]) -> tuple[str, ...]:
    reached_from: dict[str, str] = {}
    pending = deque([start])
    while True:  # Ends, because every member of the group leads back to the start.
        node = pending.popleft()
        for successor in sorted(graph.successors[node]):
            if successor == start:
                path = [node]
                while path[-1] != start:
                    path.append(reached_from[path[-1]])
                return tuple(reversed(path))
            if successor in members and successor not in reached_from:
                reached_from[successor] = node
                pending.append(successor)


def _strongly_connected_groups(graph: Graph) -> list[list[str]]:
    """Tarjan's algorithm, with its own stack instead of recursion."""
    index: dict[str, int] = {}
    lowest: dict[str, int] = {}
    open_nodes: dict[str, None] = {}  # In order of discovery, for nodes without a group yet.
    groups = []
    for root in graph.nodes:
        if root in index:
            continue
        index[root] = lowest[root] = len(index)
        open_nodes[root] = None
        work = [(root, iter(graph.successors[root]))]
        while work:
            node, successors = work[-1]
            for successor in successors:
                if successor not in index:
                    index[successor] = lowest[successor] = len(index)
                    open_nodes[successor] = None
                    work.append((successor, iter(graph.successors[successor])))
                    break
                if successor in open_nodes:
                    lowest[node] = min(lowest[node], index[successor])
            else:
                work.pop()
                if work:
                    parent = work[-1][0]
                    lowest[parent] = min(lowest[parent], lowest[node])
                if lowest[node] == index[node]:
                    group: list[str] = []
                    while not group or group[-1] != node:
                        group.append(open_nodes.popitem()[0])
                    groups.append(group)
    return groups
