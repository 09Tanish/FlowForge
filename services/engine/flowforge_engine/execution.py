"""Executes one step: checks its settings and inputs, calls its handler, checks its outputs.

Nothing here knows about the database. Every problem becomes a NodeError with a stable code.
"""

from collections.abc import Callable, Mapping
from time import monotonic
from typing import Any

from pydantic import ValidationError

from flowforge_core.contracts import InputPort, NodeType
from flowforge_core.definition import Node
from flowforge_core.failures import FailureCode, NodeError
from flowforge_core.json_values import check_json_value, parse_strictly
from flowforge_core.serialization import canonical_json
from flowforge_engine.connectors import Context
from flowforge_engine.handlers import Handlers, Task


def execute_node(  # noqa: PLR0913 - each is a different part of the work
    node: Node,
    contract: NodeType,
    handlers: Handlers,
    received: Mapping[str, list[Any]],
    *,
    run_input: Any,
    operation: str,
    max_bytes: int,
    handler_took: Callable[[float], None] = lambda _: None,
    context: Context | None = None,
) -> Mapping[str, Any]:
    """Return the data for each output port that the node used.

    Received are the values that arrived at each input port, in the order of the connections.
    The seconds of the handler alone are passed on, whatever it does.
    """
    handler = handlers.get((node.type, node.type_version))
    if handler is None:
        message = "This release of FlowForge can't execute this type of node."
        raise NodeError(FailureCode.UNSUPPORTED_NODE, message)
    try:
        settings = parse_strictly(contract.settings, node.settings)
    except ValidationError:
        message = "The settings of the node aren't valid."
        raise NodeError(FailureCode.INVALID_CONFIGURATION, message) from None
    inputs = {}
    for port in contract.inputs:
        if values := received.get(port.name):
            inputs[port.name] = _check_input(port, values)
        elif port.required:
            message = f"Nothing arrived at the input {port.name!r}."
            raise NodeError(FailureCode.MISSING_INPUT, message)

    task = Task(settings, inputs, run_input, operation, context or Context())
    began = monotonic()
    try:
        outputs = handler(task)
    finally:
        handler_took(monotonic() - began)
    for name, value in outputs.items():
        _check_output(contract, name, value, max_bytes)
    return outputs


def _check_input(port: InputPort, values: list[Any]) -> Any:
    if not all(map(port.data_type.accepts, values)):
        message = f"The input {port.name!r} needs data of the type {port.data_type}."
        raise NodeError(FailureCode.INVALID_INPUT_TYPE, message)
    if port.multiple:
        return values
    (value,) = values  # Validation allows only one connection.
    return value


def _check_output(contract: NodeType, name: str, value: Any, max_bytes: int) -> None:
    port = contract.output(name)
    if port is None or not port.data_type.accepts(value):
        message = "The node returned something that its contract doesn't allow."
        raise NodeError(FailureCode.INVALID_OUTPUT, message)
    try:
        fits = _check_json(value, max_bytes)
    except ValueError:
        message = f"The output {name!r} can't be stored as JSON, or is nested too deeply."
        raise NodeError(FailureCode.INVALID_OUTPUT, message) from None
    if not fits:
        message = f"The output {name!r} is larger than {max_bytes // 1024} KiB."
        raise NodeError(FailureCode.OUTPUT_TOO_LARGE, message)


def _check_json(value: Any, max_bytes: int) -> bool:
    """Raise ValueError if it isn't JSON, and return whether it fits into this many bytes.

    An object is checked field by field, up to the limit. It can contain the same large value 200
    times, and checking all of them took 20 seconds and 400 MiB.
    """
    fields = [{key: value[key]} for key in value] if isinstance(value, dict) and value else [value]
    # Each field counts one less, because one comma replaces a closing and an opening brace.
    size = 1
    for field in fields:
        check_json_value(field)
        size += len(canonical_json(field).encode()) - 1
        if size > max_bytes:
            return False
    return True
