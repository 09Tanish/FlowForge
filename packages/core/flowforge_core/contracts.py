"""What each kind of node promises: its settings, its ports and what may be connected to them."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType

from pydantic import BaseModel, ConfigDict

from flowforge_core.definition import DEFAULT_PORT
from flowforge_core.failures import FailureCode, is_retryable

# FlowForge itself can report these for every step, so no contract has to list them.
COMMON_FAILURES = frozenset(
    {
        FailureCode.INVALID_CONFIGURATION,
        FailureCode.UNSUPPORTED_NODE,
        FailureCode.INVALID_OUTPUT,
        FailureCode.NODE_FAILED,
        FailureCode.TIMEOUT,
        FailureCode.LEASE_LOST,
        FailureCode.RECOVERY_LIMIT_EXCEEDED,
        FailureCode.OUTCOME_UNKNOWN,
        FailureCode.INTERNAL_ERROR,
    }
)


class DataType(StrEnum):
    ANY = "any"
    OBJECT = "object"
    ARRAY = "array"
    STRING = "string"
    NUMBER = "number"
    BOOLEAN = "boolean"

    def can_feed(self, target: "DataType") -> bool:
        """Whether a connection is allowed. With ANY, only the data itself can tell."""
        return self is target or DataType.ANY in (self, target)

    def accepts(self, value: object) -> bool:
        """Whether a JSON value has this type. Nothing is converted, and true isn't a number."""
        match self:
            case DataType.ANY:
                return True
            case DataType.OBJECT:
                return isinstance(value, dict)
            case DataType.ARRAY:
                return isinstance(value, list)
            case DataType.STRING:
                return isinstance(value, str)
            case DataType.BOOLEAN:
                return isinstance(value, bool)
            case DataType.NUMBER:
                return isinstance(value, int | float) and not isinstance(value, bool)


@dataclass(frozen=True)
class InputPort:
    name: str = DEFAULT_PORT
    data_type: DataType = DataType.ANY
    required: bool = True  # The step is skipped if nothing arrives here.
    multiple: bool = False  # Accepts several connections, and then receives a list.


@dataclass(frozen=True)
class OutputPort:
    """Any number of connections may start here."""

    name: str = DEFAULT_PORT
    data_type: DataType = DataType.ANY


class NodeSettings(BaseModel):
    """Base for the settings of a node type. Without fields, it allows no settings."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, hide_input_in_errors=True)


@dataclass(frozen=True)
class NodeType:
    """The contract of one version of a node type. A published version never changes."""

    name: str
    version: int
    title: str
    settings: type[NodeSettings] = NodeSettings
    inputs: tuple[InputPort, ...] = (InputPort(),)
    outputs: tuple[OutputPort, ...] = (OutputPort(),)
    # Whether it does no harm to execute a step again, even while an execution that was given up
    # still goes on. This is the only place that says so, and no workflow can change it. False for
    # everything that has effects outside FlowForge and can't recognise a repetition.
    repeatable: bool = False
    # What can go wrong because of its settings, its data or a service, besides COMMON_FAILURES.
    failures: frozenset[FailureCode] = frozenset()
    description: str = ""  # One sentence for people who choose a node.

    def __post_init__(self) -> None:
        for ports in (self.inputs, self.outputs):
            if len({port.name for port in ports}) != len(ports):
                raise ValueError(f"{self.name} {self.version} has two ports with the same name")

    @property
    def is_start(self) -> bool:
        """A node without inputs starts by itself. Every other node needs a connection."""
        return not self.inputs

    @property
    def possible_failures(self) -> frozenset[FailureCode]:
        return self.failures | COMMON_FAILURES

    @property
    def retryable_failures(self) -> frozenset[FailureCode]:
        """The failures after which a workflow may ask for another attempt."""
        return frozenset(
            code
            for code in self.possible_failures
            if is_retryable(code, repeatable=self.repeatable)
        )

    def input(self, name: str) -> InputPort | None:
        return next((port for port in self.inputs if port.name == name), None)

    def output(self, name: str) -> OutputPort | None:
        return next((port for port in self.outputs if port.name == name), None)


class NodeRegistry:
    """A fixed set of node types."""

    def __init__(self, types: Iterable[NodeType]) -> None:
        versions: dict[str, dict[int, NodeType]] = {}
        for node_type in types:
            known = versions.setdefault(node_type.name, {})
            if node_type.version in known:
                raise ValueError(f"{node_type.name} {node_type.version} is registered twice")
            known[node_type.version] = node_type
        self._versions: Mapping[str, Mapping[int, NodeType]] = MappingProxyType(
            {name: MappingProxyType(dict(sorted(versions[name].items()))) for name in versions}
        )

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(sorted(self._versions))

    def versions(self, name: str) -> Mapping[int, NodeType]:
        """Return every version of a type, oldest first. Empty if the type is unknown."""
        return self._versions.get(name, MappingProxyType({}))

    def latest(self, name: str) -> NodeType:
        versions = self._versions[name]
        return versions[max(versions)]
