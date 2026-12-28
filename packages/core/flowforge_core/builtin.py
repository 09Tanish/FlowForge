"""The node types that FlowForge starts with. Only their contracts: the engine executes them."""

from typing import Annotated, Literal, Self

from pydantic import Field, JsonValue, model_validator

from flowforge_core.connectors import CONNECTOR_TYPES
from flowforge_core.contracts import (
    DataType,
    InputPort,
    NodeRegistry,
    NodeSettings,
    NodeType,
    OutputPort,
)
from flowforge_core.failures import FailureCode

FieldName = Annotated[str, Field(min_length=1, max_length=200)]


class ConstantSettings(NodeSettings):
    value: JsonValue


class MapFieldsSettings(NodeSettings):
    # New field name → name of the field in the incoming object.
    fields: Annotated[dict[FieldName, FieldName], Field(min_length=1, max_length=200)]


class ConditionSettings(NodeSettings):
    field: FieldName
    operator: Literal["exists", "equals", "not_equals", "greater_than", "less_than"]
    value: JsonValue = None

    @model_validator(mode="after")
    def check_value(self) -> Self:
        has_value = "value" in self.model_fields_set
        if self.operator == "exists":
            if has_value:
                raise ValueError("'exists' takes no value")
        elif not has_value:
            raise ValueError(f"{self.operator!r} needs a value")
        elif self.operator in ("greater_than", "less_than") and (
            isinstance(self.value, bool) or not isinstance(self.value, int | float)
        ):
            raise ValueError(f"{self.operator!r} needs a number")
        return self


_OBJECT_IN = (InputPort(data_type=DataType.OBJECT),)
_LARGE_OUTPUT = frozenset({FailureCode.OUTPUT_TOO_LARGE})
_WRONG_INPUT = frozenset({FailureCode.INVALID_INPUT_TYPE, FailureCode.MISSING_INPUT})

# The core.* types only calculate from their settings and inputs, so repeating them is harmless, and
# they have no temporary failure of their own. connectors.py has the others.
BUILTIN_TYPES = NodeRegistry(
    [
        NodeType(
            "core.manual_start",
            1,
            "Manual start",
            inputs=(),
            repeatable=True,
            failures=_LARGE_OUTPUT,
            description="Starts the workflow and hands on the input of the run.",
        ),
        NodeType(
            "core.constant",
            1,
            "Constant value",
            ConstantSettings,
            repeatable=True,
            failures=_LARGE_OUTPUT,
            description="Always sends the same value.",
        ),
        NodeType(
            "core.pass_through",
            1,
            "Pass through",
            repeatable=True,
            description="Sends on what it receives, without a change.",
        ),
        NodeType(
            "core.map_fields",
            1,
            "Choose and rename fields",
            MapFieldsSettings,
            inputs=_OBJECT_IN,
            outputs=(OutputPort(data_type=DataType.OBJECT),),
            repeatable=True,
            failures=_WRONG_INPUT | _LARGE_OUTPUT,
            description="Builds an object from chosen fields of another one.",
        ),
        NodeType(
            "core.condition",
            1,
            "Condition",
            ConditionSettings,
            inputs=_OBJECT_IN,
            outputs=(OutputPort("true", DataType.OBJECT), OutputPort("false", DataType.OBJECT)),
            repeatable=True,
            failures=_WRONG_INPUT,
            description="Sends its input one way or the other, depending on a field.",
        ),
        NodeType(
            "core.merge",
            1,
            "Merge",
            inputs=(InputPort(multiple=True),),
            outputs=(OutputPort(data_type=DataType.ARRAY),),
            repeatable=True,
            failures=_LARGE_OUTPUT | {FailureCode.INPUT_TOO_LARGE},
            description="Waits for all paths and collects what arrives in a list.",
        ),
        *CONNECTOR_TYPES,
    ]
)
