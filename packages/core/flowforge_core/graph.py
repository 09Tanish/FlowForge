"""Checks a workflow as a whole, before it is published."""

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from graphlib import CycleError, TopologicalSorter
from heapq import heapify, heappop, heappush

from pydantic import BaseModel, ValidationError

from flowforge_core.definition import DEFAULT_PORT, WorkflowDefinition


@dataclass(frozen=True)
class NodeType:
    """What a kind of node promises to workflows. How it is executed is not the business of core."""

    name: str
    version: int
    settings: type[BaseModel]
    inputs: frozenset[str] = frozenset({DEFAULT_PORT})
    outputs: frozenset[str] = frozenset({DEFAULT_PORT})


class ProblemCode(StrEnum):
    NO_NODES = "no_nodes"
    DUPLICATE_NODE = "duplicate_node"
    UNKNOWN_TYPE = "unknown_type"
    INVALID_SETTING = "invalid_setting"
    UNKNOWN_NODE = "unknown_node"
    UNKNOWN_PORT = "unknown_port"
    DUPLICATE_EDGE = "duplicate_edge"
    CYCLE = "cycle"


@dataclass(frozen=True)
class Problem:
    code: ProblemCode
    message: str
    nodes: tuple[str, ...] = ()
    edge: int | None = None  # Position in WorkflowDefinition.edges.


def find_problems(
    definition: WorkflowDefinition, types: Mapping[tuple[str, int], NodeType]
) -> list[Problem]:
    """List everything that prevents publishing. An empty list means that the workflow can run."""
    return [
        *_node_problems(definition, types),
        *_edge_problems(definition, types),
        *_cycles(definition),
    ]


def _node_problems(
    definition: WorkflowDefinition, types: Mapping[tuple[str, int], NodeType]
) -> list[Problem]:
    if not definition.nodes:
        return [Problem(ProblemCode.NO_NODES, "The workflow has no nodes.")]
    problems = [
        Problem(ProblemCode.DUPLICATE_NODE, f"{count} nodes have the ID {node!r}.", (node,))
        for node, count in Counter(node.id for node in definition.nodes).items()
        if count > 1
    ]
    for node in definition.nodes:
        node_type = types.get((node.type, node.type_version))
        if node_type is None:
            message = f"There is no node type {node.type!r} with version {node.type_version}."
            problems.append(Problem(ProblemCode.UNKNOWN_TYPE, message, (node.id,)))
            continue
        try:
            node_type.settings.model_validate(node.settings)
        except ValidationError as error:
            for item in error.errors(include_input=False, include_url=False, include_context=False):
                place = ".".join(str(part) for part in item["loc"]) or "settings"
                message = f"{place}: {item['msg']}"
                problems.append(Problem(ProblemCode.INVALID_SETTING, message, (node.id,)))
    return problems


def _edge_problems(
    definition: WorkflowDefinition, types: Mapping[tuple[str, int], NodeType]
) -> list[Problem]:
    problems: list[Problem] = []
    # None stands for an unknown type. That is reported at the node, not again at each edge.
    node_types = {node.id: types.get((node.type, node.type_version)) for node in definition.nodes}
    seen = set()
    for index, edge in enumerate(definition.edges):
        for node, port, side in (
            (edge.source, edge.source_port, "output"),
            (edge.target, edge.target_port, "input"),
        ):
            if node not in node_types:
                message = f"The edge refers to a node that doesn't exist: {node!r}."
                problems.append(Problem(ProblemCode.UNKNOWN_NODE, message, (node,), index))
                continue
            node_type = node_types[node]
            if node_type is None:
                continue
            if port not in (node_type.outputs if side == "output" else node_type.inputs):
                message = f"Node {node!r} has no {side} port {port!r}."
                problems.append(Problem(ProblemCode.UNKNOWN_PORT, message, (node,), index))
        if edge in seen:
            ends = (edge.source, edge.target)
            message = "The same connection exists twice."
            problems.append(Problem(ProblemCode.DUPLICATE_EDGE, message, ends, index))
        seen.add(edge)
    return problems


def _predecessors(definition: WorkflowDefinition) -> dict[str, list[str]]:
    predecessors: dict[str, list[str]] = {node.id: [] for node in definition.nodes}
    for edge in definition.edges:
        if edge.source in predecessors and edge.target in predecessors:
            predecessors[edge.target].append(edge.source)
    return predecessors


def _cycles(definition: WorkflowDefinition) -> list[Problem]:
    """Report loops that share no node. Loops that overlap appear once the first is fixed."""
    problems = []
    remaining = _predecessors(definition)
    while True:
        try:
            TopologicalSorter(remaining).prepare()
        except CycleError as error:
            loop: list[str] = error.args[1]
            message = f"Nodes form a loop: {' → '.join(loop)}."
            problems.append(Problem(ProblemCode.CYCLE, message, tuple(loop[:-1])))
            remaining = {
                node: [source for source in sources if source not in loop]
                for node, sources in remaining.items()
                if node not in loop
            }
        else:
            return problems


def execution_order(definition: WorkflowDefinition) -> list[str]:
    """Order nodes after everything they depend on, and otherwise by ID, so it never varies."""
    sorter = TopologicalSorter(_predecessors(definition))
    sorter.prepare()
    order = []
    ready = list(sorter.get_ready())
    heapify(ready)
    while ready:
        node = heappop(ready)
        order.append(node)
        sorter.done(node)
        for successor in sorter.get_ready():
            heappush(ready, successor)
    return order
