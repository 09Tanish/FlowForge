"""Short ways to write workflows, and random ones for property tests."""

from typing import Any

from hypothesis import strategies as st

from flowforge_core.contracts import (
    DataType,
    InputPort,
    NodeRegistry,
    NodeSettings,
    NodeType,
    OutputPort,
)
from flowforge_core.definition import WorkflowDefinition, WorkflowDefinitionV2
from flowforge_core.failures import FailureCode
from flowforge_core.json_values import parse_strictly


class LimitSettings(NodeSettings):
    limit: int = 1


ANY_IN = (InputPort(multiple=True),)
SERVICE = frozenset(
    {
        FailureCode.DEPENDENCY_UNAVAILABLE,
        FailureCode.RATE_LIMITED,
        FailureCode.SERVICE_FAILED,
        FailureCode.AUTHENTICATION_FAILED,
    }
)
TYPES = NodeRegistry(
    [
        NodeType("t.start", 1, "Start", inputs=()),
        NodeType("t.step", 1, "Step", LimitSettings, inputs=ANY_IN),
        NodeType(
            "t.branch",
            1,
            "Branch",
            inputs=ANY_IN,
            outputs=(OutputPort("yes"), OutputPort("no")),
        ),
        NodeType(
            "t.pair",
            1,
            "Pair",
            inputs=(InputPort("left"), InputPort("right"), InputPort("extra", required=False)),
        ),
        NodeType("t.optional", 1, "Optional", inputs=(InputPort(required=False),)),
        NodeType("t.number", 1, "Number", outputs=(OutputPort(data_type=DataType.NUMBER),)),
        NodeType("t.text", 1, "Text", inputs=(InputPort(data_type=DataType.STRING),)),
        NodeType("t.old", 1, "Old", inputs=()),
        NodeType("t.old", 3, "Old", inputs=()),
        # They use a service. Only the first one may be repeated.
        NodeType("t.load", 1, "Load", inputs=ANY_IN, repeatable=True, failures=SERVICE),
        NodeType("t.pay", 1, "Pay", inputs=ANY_IN, failures=SERVICE),
    ]
)
# The same two for the beginning of a workflow, which makes tests with a single step possible.
SERVICES = NodeRegistry(
    [
        *(kind for name in TYPES.names for kind in TYPES.versions(name).values()),
        NodeType("t.load_first", 1, "Load", inputs=(), repeatable=True, failures=SERVICE),
        NodeType("t.pay_first", 1, "Pay", inputs=(), failures=SERVICE),
    ]
)


def document(nodes: str, *edges: str) -> dict[str, Any]:
    """document("a:start b:pair", "a>b.left") uses "main" for ports that aren't named."""
    parsed_edges = []
    for number, edge in enumerate(edges, 1):
        source, target = (end.partition(".") for end in edge.split(">"))
        parsed_edges.append(
            {
                "id": f"e{number}",
                "source": source[0],
                "source_port": source[2] or "main",
                "target": target[0],
                "target_port": target[2] or "main",
            }
        )
    parsed_nodes = []
    for node in nodes.split():
        name, _, kind = node.partition(":")
        parsed_nodes.append(
            {"id": name, "type": f"t.{kind or 'step'}", "type_version": 1, "name": name}
        )
    return {
        "schema_version": 1,
        "id": "test",
        "version": 1,
        "name": "Test",
        "nodes": parsed_nodes,
        "edges": parsed_edges,
    }


def workflow(nodes: str, *edges: str) -> WorkflowDefinition:
    return parse_strictly(WorkflowDefinition, document(nodes, *edges))


def document_2(
    nodes: str, *edges: str, retry: Any = None, deadline: int | None = None
) -> dict[str, Any]:
    """The same in format 2. Every node gets the retry policy."""
    old = document(nodes, *edges)
    described = [node | {"retry": retry} for node in old["nodes"]]
    limits = {"deadline_seconds": deadline}
    return old | {"schema_version": 2, "nodes": described, "limits": limits}


def workflow_2(nodes: str, *edges: str, **options: Any) -> WorkflowDefinitionV2:
    return parse_strictly(WorkflowDefinitionV2, document_2(nodes, *edges, **options))


@st.composite
def valid_workflows(draw: st.DrawFn, max_nodes: int = 9) -> WorkflowDefinition:
    """Node n0 comes first, and every node depends only on earlier ones."""
    kinds = ["start"]
    edges: list[str] = []
    for index in range(1, draw(st.integers(1, max_nodes))):
        kind = draw(
            st.sampled_from(["start", "step", "step", "branch", "branch", "pair", "optional"])
        )
        kinds.append(kind)
        outputs = [
            f"n{before}.{port.name}"
            for before in range(index)
            for port in TYPES.latest(f"t.{kinds[before]}").outputs
        ]
        contract = TYPES.latest(f"t.{kind}")
        for port in contract.inputs:
            # The only input of a node must be connected, or nothing would lead to it.
            least = 1 if port.required or len(contract.inputs) == 1 else 0
            most = 4 if port.multiple else 1
            sources = st.lists(st.sampled_from(outputs), min_size=least, max_size=most, unique=True)
            edges += [f"{source}>n{index}.{port.name}" for source in draw(sources)]
    return workflow(
        " ".join(f"n{index}:{kind}" for index, kind in enumerate(kinds)),
        *draw(st.permutations(edges)),
    )
