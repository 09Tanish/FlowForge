"""Decides whether a workflow can run, and reports everything that is wrong at once.

A mistake is reported where it was made. Its consequences elsewhere are left out.
"""

from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping, Sequence
from difflib import get_close_matches

from pydantic import ValidationError
from pydantic_core import ErrorDetails

from flowforge_core.contracts import InputPort, NodeRegistry, NodeType, OutputPort
from flowforge_core.definition import (
    SCHEMA_VERSION,
    AnyDefinition,
    Edge,
    Node,
    NodeV2,
    is_format_2,
    read_definition,
)
from flowforge_core.failures import FAILURE_RULES, FailureCode, RetryRule
from flowforge_core.graph import Graph, find_cycles, reachable_from
from flowforge_core.issues import Issue, IssueCode, Severity, ValidationResult
from flowforge_core.json_values import parse_strictly
from flowforge_core.retries import RetryPolicy
from flowforge_core.serialization import InvalidJsonError, parse_json

# Comparing names is slow, so a node in a very large workflow gets no suggestion.
MAX_CANDIDATES = 200


def validate_text(
    text: str | bytes, types: NodeRegistry, *, formats: Collection[int] = (SCHEMA_VERSION,)
) -> ValidationResult:
    """Validate a workflow that arrives as JSON text."""
    try:
        document = parse_json(text)
    except InvalidJsonError as error:
        return ValidationResult(
            (Issue(IssueCode.INVALID_JSON, f"This isn't valid JSON: {error}."),)
        )
    return validate_document(document, types, formats=formats)


def validate_document(
    document: object, types: NodeRegistry, *, formats: Collection[int] = (SCHEMA_VERSION,)
) -> ValidationResult:
    """Validate parsed JSON. What can't be read is reported, and the rest is still checked.

    The caller says which versions of the format it accepts. Format 2 has to be asked for.
    """
    version = document.get("schema_version") if isinstance(document, Mapping) else None
    if isinstance(version, int) and version not in formats:
        message = f"Version {version} of the workflow format isn't supported."
        readable = " and ".join(map(str, sorted(formats)))
        hint = f"This release reads version{'s' * (len(formats) > 1)} {readable}."
        code = IssueCode.UNSUPPORTED_SCHEMA_VERSION
        return ValidationResult((Issue(code, message, ("schema_version",), hint=hint),))
    try:
        definition = read_definition(document)
    except ValidationError as error:
        return ValidationResult.of(_check_what_is_readable(document, error, types))
    except (RecursionError, TypeError, ValueError):
        issue = Issue(IssueCode.INVALID_FORMAT, "The document isn't made of ordinary JSON values.")
        return ValidationResult((issue,))
    return validate_workflow(definition, types)


def validate_workflow(definition: AnyDefinition, types: NodeRegistry) -> ValidationResult:
    """Validate a well-formed workflow. O(V + E), plus sorting."""
    nodes, edges = list(enumerate(definition.nodes)), list(enumerate(definition.edges))
    return ValidationResult.of(_check(nodes, edges, types))


def _check_what_is_readable(
    document: object, error: ValidationError, types: NodeRegistry
) -> list[Issue]:
    found = _details(error)
    issues = [
        Issue(
            IssueCode.INVALID_FORMAT,
            f"{detail['msg'].removeprefix('Value error, ')}.",
            detail["loc"],
            nodes=_id_at(document, "nodes", detail["loc"]),
            edges=_id_at(document, "edges", detail["loc"]),
        )
        for detail in found
    ]
    unreadable = {detail["loc"][:2] for detail in found}
    broken_lists = {("nodes",), ("edges",)} & unreadable
    if not isinstance(document, Mapping) or () in unreadable or broken_lists:
        return issues

    node_model = NodeV2 if is_format_2(document) else Node
    nodes, edges, unreadable_nodes = [], [], set()
    for index, item in enumerate(document.get("nodes", ())):
        if ("nodes", index) not in unreadable:
            nodes.append((index, parse_strictly(node_model, item)))
        elif known := _id_at(document, "nodes", ("nodes", index)):
            unreadable_nodes.add(known[0])
        else:
            return issues  # Without its ID, nobody can tell which edges mean this node.
    for index, item in enumerate(document.get("edges", ())):
        if ("edges", index) not in unreadable:
            edges.append((index, parse_strictly(Edge, item)))
    complete = not any(place[0] == "edges" for place in unreadable)
    return issues + _check(nodes, edges, types, unreadable_nodes, all_edges_known=complete)


def _id_at(document: object, section: str, location: Sequence[str | int]) -> tuple[str, ...]:
    match location, document:
        case (str(first), int(index), *_), Mapping() if first == section:
            item = document[section][index]
        case _:
            return ()
    name = item.get("id") if isinstance(item, Mapping) else None
    return (name,) if isinstance(name, str) else ()


def _check(
    nodes: Sequence[tuple[int, Node]],
    edges: Sequence[tuple[int, Edge]],
    types: NodeRegistry,
    unreadable: Collection[str] = (),
    *,
    all_edges_known: bool = True,
) -> list[Issue]:
    issues: list[Issue] = []
    if not nodes and not unreadable:
        hint = "Add a node that starts the workflow."
        issues.append(Issue(IssueCode.EMPTY_WORKFLOW, "The workflow has no nodes.", hint=hint))

    # None stands for a node whose contract is unknown. That is reported once, at the node.
    contracts: dict[str, NodeType | None] = dict.fromkeys(unreadable)
    places: dict[str, int] = {}
    for index, node in nodes:
        contract = _check_node(index, node, types, issues)
        if node.id in contracts:
            message = f"Another node already has the ID {node.id!r}."
            location = ("nodes", index, "id")
            hint = "Give every node its own ID."
            issues.append(
                Issue(IssueCode.DUPLICATE_NODE_ID, message, location, (node.id,), hint=hint)
            )
            contracts[node.id] = None  # Edges to this ID are ambiguous.
        else:
            contracts[node.id] = contract
        places.setdefault(node.id, index)

    if nodes and all(contract and not contract.is_start for contract in contracts.values()):
        starts = [name for name in types.names if types.latest(name).is_start]
        issues.append(
            Issue(
                IssueCode.NO_START,
                "No node starts the workflow.",
                hint=f"Add one of these: {', '.join(starts)}." if starts else None,
            )
        )

    edge_check = _EdgeCheck(contracts, issues)
    for index, edge in edges:
        edge_check.check(index, edge)
    known = [
        (edge.source, edge.target)
        for _, edge in edges
        if edge.source in contracts and edge.target in contracts and edge.source != edge.target
    ]
    graph = Graph.build(contracts, known)
    for cycle in find_cycles(graph):
        first = next((name for name in cycle if name in places), None)
        issues.append(
            Issue(
                IssueCode.CYCLE,
                f"These nodes form a loop: {' → '.join([*cycle, cycle[0]])}.",
                ("nodes", places[first]) if first else (),
                cycle,
                hint="Remove one of the connections in the loop.",
            )
        )
    if all_edges_known:
        _check_inputs(graph, contracts, places, edge_check.attempted, issues)
    return issues


def _check_node(
    index: int, node: Node, types: NodeRegistry, issues: list[Issue]
) -> NodeType | None:
    contract = _check_type(index, node, types, issues)
    if isinstance(node, NodeV2) and node.retry:
        _check_retry(index, node, node.retry, contract, issues)
    return contract


def _check_retry(
    index: int, node: NodeV2, policy: RetryPolicy, contract: NodeType | None, issues: list[Issue]
) -> None:
    """The format accepts every code, so that a later one doesn't need a new format."""
    wrong = False
    for position, name in enumerate(policy.on):
        if name not in FailureCode:
            code, message = IssueCode.UNKNOWN_FAILURE_CODE, f"No step can fail with {name!r}."
            hint = _suggest(name, [known.value for known in FailureCode])
        elif FAILURE_RULES[FailureCode(name)].retry is RetryRule.NEVER:
            code = IssueCode.FAILURE_NOT_RETRYABLE
            message, hint = f"A step is never tried again after {name!r}.", "Remove this code."
        else:
            continue
        wrong = True
        place = ("nodes", index, "retry", "on", position)
        issues.append(Issue(code, message, place, (node.id,), hint=hint))
    if contract and not wrong and contract.retryable_failures.isdisjoint(policy.on):
        reason = "can't fail that way" if contract.repeatable else "has effects outside FlowForge"
        issues.append(
            Issue(
                IssueCode.RETRY_WITHOUT_EFFECT,
                f"{node.id!r} is never tried again after these failures, because it {reason}.",
                ("nodes", index, "retry"),
                (node.id,),
                hint=_available(sorted(contract.retryable_failures)),
                severity=Severity.WARNING,
            )
        )


def _check_type(
    index: int, node: Node, types: NodeRegistry, issues: list[Issue]
) -> NodeType | None:
    versions = types.versions(node.type)
    if not versions:
        issues.append(
            Issue(
                IssueCode.UNKNOWN_NODE_TYPE,
                f"The node type {node.type!r} doesn't exist.",
                ("nodes", index, "type"),
                (node.id,),
                hint=_suggest(node.type, types.names),
            )
        )
        return None
    contract = versions.get(node.type_version)
    location = ("nodes", index, "type_version")
    if contract is None:
        message = f"Version {node.type_version} of {node.type!r} doesn't exist."
        hint = f"Available: {', '.join(map(str, versions))}."
        issues.append(
            Issue(IssueCode.UNSUPPORTED_NODE_VERSION, message, location, (node.id,), hint=hint)
        )
        return None
    latest = max(versions)
    if node.type_version < latest:
        issues.append(
            Issue(
                IssueCode.OUTDATED_NODE_VERSION,
                f"{node.type!r} has a newer version than {node.type_version}.",
                location,
                (node.id,),
                hint=f"Version {latest} is available. This one keeps working.",
                severity=Severity.WARNING,
            )
        )
    try:
        parse_strictly(contract.settings, node.settings)
    except ValidationError as error:
        issues += [
            Issue(
                IssueCode.INVALID_SETTING,
                f"{detail['msg'].removeprefix('Value error, ')}.",
                ("nodes", index, "settings", *detail["loc"]),
                (node.id,),
            )
            for detail in _details(error)
        ]
    return contract


class _EdgeCheck:
    """Checks connections one after another, and remembers what it has seen."""

    def __init__(self, contracts: Mapping[str, NodeType | None], issues: list[Issue]) -> None:
        self.contracts = contracts
        self.issues = issues
        self.ids: set[str] = set()
        self.connections: set[tuple[str, str, str, str]] = set()
        self.occupied: set[tuple[str, str]] = set()
        # The input ports that each node has connections to. None stands for an unknown port.
        self.attempted: dict[str, set[str | None]] = defaultdict(set)

    def check(self, index: int, edge: Edge) -> None:
        self.index, self.edge = index, edge
        if edge.id in self.ids:
            message = f"Another connection already has the ID {edge.id!r}."
            hint = "Give every connection its own ID."
            self._report(IssueCode.DUPLICATE_EDGE_ID, message, "id", hint)
        self.ids.add(edge.id)

        if edge.source not in self.contracts:
            message = f"The connection starts at {edge.source!r}, which doesn't exist."
            found = _suggest(edge.source, self.contracts)
            self._report(IssueCode.UNKNOWN_SOURCE_NODE, message, "source", found)
        if edge.target not in self.contracts:
            message = f"The connection leads to {edge.target!r}, which doesn't exist."
            found = _suggest(edge.target, self.contracts)
            self._report(IssueCode.UNKNOWN_TARGET_NODE, message, "target", found)
        if edge.source == edge.target and edge.source in self.contracts:
            message, hint = f"{edge.source!r} is connected to itself.", "Remove this connection."
            self._report(IssueCode.SELF_CONNECTION, message, hint=hint)
            return

        output = self._check_output(edge)
        port = self._check_input(edge)
        if port:
            self._check_connection(edge, output, port)

    def _check_output(self, edge: Edge) -> OutputPort | None:
        source = self.contracts.get(edge.source)
        output = source.output(edge.source_port) if source else None
        if source and not output:
            message = f"{edge.source!r} has no output {edge.source_port!r}."
            hint = _available(port.name for port in source.outputs)
            self._report(IssueCode.UNKNOWN_OUTPUT_PORT, message, "source_port", hint)
        return output

    def _check_input(self, edge: Edge) -> InputPort | None:
        target = self.contracts.get(edge.target)
        if not target:
            return None
        port = target.input(edge.target_port)
        self.attempted[edge.target].add(port.name if port else None)
        if target.is_start:
            message = f"{edge.target!r} starts the workflow, so nothing can lead to it."
            hint = "Remove this connection."
            self._report(IssueCode.START_HAS_INPUT, message, "target", hint)
        elif not port:
            message = f"{edge.target!r} has no input {edge.target_port!r}."
            hint = _available(known.name for known in target.inputs)
            self._report(IssueCode.UNKNOWN_INPUT_PORT, message, "target_port", hint)
        return port

    def _check_connection(self, edge: Edge, output: OutputPort | None, port: InputPort) -> None:
        connection = (edge.source, edge.source_port, edge.target, edge.target_port)
        if connection in self.connections:
            message, hint = "The same connection exists already.", "Remove this connection."
            self._report(IssueCode.DUPLICATE_CONNECTION, message, hint=hint)
            return
        self.connections.add(connection)
        if not port.multiple and (edge.target, port.name) in self.occupied:
            message = f"Input {port.name!r} of {edge.target!r} accepts only one connection."
            hint = "Join the branches with a merge node first."
            self._report(IssueCode.TOO_MANY_CONNECTIONS, message, hint=hint)
        self.occupied.add((edge.target, port.name))
        if output and not output.data_type.can_feed(port.data_type):
            message = (
                f"{edge.source!r} sends {output.data_type}, "
                f"but {edge.target!r} expects {port.data_type}."
            )
            hint = "Put a node in between that converts the data."
            self._report(IssueCode.INCOMPATIBLE_TYPES, message, hint=hint)

    def _report(
        self,
        code: IssueCode,
        message: str,
        field: str | None = None,
        hint: str | None = None,
    ) -> None:
        place = ("edges", self.index)
        location = (*place, field) if field else place
        ends = dict.fromkeys((self.edge.source, self.edge.target))
        nodes = tuple(name for name in ends if name in self.contracts)
        self.issues.append(Issue(code, message, location, nodes, (self.edge.id,), hint))


def _check_inputs(
    graph: Graph,
    contracts: Mapping[str, NodeType | None],
    places: Mapping[str, int],
    attempted: Mapping[str, set[str | None]],
    issues: list[Issue],
) -> None:
    explained = set()  # Nodes that start a run, or that already have a problem of their own.
    for name, contract in contracts.items():
        ports = attempted.get(name, set())
        missing = []
        # A connection to a wrong port was probably meant for the one that is missing.
        if contract and None not in ports:
            missing = [p.name for p in contract.inputs if p.required and p.name not in ports]
        for port in missing:
            issues.append(
                Issue(
                    IssueCode.MISSING_INPUT,
                    f"Nothing is connected to input {port!r} of {name!r}.",
                    ("nodes", places[name]),
                    (name,),
                    hint=f"Connect a node to {port!r}, or remove {name!r}.",
                )
            )
        has_lost_source = bool(ports) and not graph.predecessors[name]
        if contract is None or contract.is_start or missing or None in ports or has_lost_source:
            explained.add(name)
    explained.update(
        name for issue in issues if issue.code is IssueCode.CYCLE for name in issue.nodes
    )

    reached = reachable_from(graph, explained)
    for name in graph.nodes:
        if name not in reached:
            issues.append(
                Issue(
                    IssueCode.UNREACHABLE_NODE,
                    f"No start leads to {name!r}, so it would never run.",
                    ("nodes", places[name]),
                    (name,),
                    hint=f"Connect it to the rest of the workflow, or remove {name!r}.",
                )
            )


def _details(error: ValidationError) -> list[ErrorDetails]:
    """Leave out the input, because settings can hold private values."""
    return error.errors(include_url=False, include_context=False, include_input=False)


def _suggest(name: str, known: Iterable[str]) -> str | None:
    candidates = list(known)
    close = get_close_matches(name, candidates, n=1) if len(candidates) <= MAX_CANDIDATES else []
    return f"Did you mean {close[0]!r}?" if close else None


def _available(names: Iterable[str]) -> str:
    listed = ", ".join(names)
    return f"Available: {listed}." if listed else "This node has none."
