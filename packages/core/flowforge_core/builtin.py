"""The node types that FlowForge starts with. Only their contracts: the engine executes them."""

from typing import Annotated, Literal, Self

from pydantic import Field, JsonValue, model_validator

from flowforge_core.contracts import (
    DataType,
    InputPort,
    NodeRegistry,
    NodeSettings,
    NodeType,
    OutputPort,
)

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

BUILTIN_TYPES = NodeRegistry(
    [
        NodeType("core.manual_start", 1, "Manual start", inputs=()),
        NodeType("core.constant", 1, "Constant value", ConstantSettings),
        NodeType("core.pass_through", 1, "Pass through"),
        NodeType(
            "core.map_fields",
            1,
            "Choose and rename fields",
            MapFieldsSettings,
            inputs=_OBJECT_IN,
            outputs=(OutputPort(data_type=DataType.OBJECT),),
        ),
        NodeType(
            "core.condition",
            1,
            "Condition",
            ConditionSettings,
            inputs=_OBJECT_IN,
            outputs=(OutputPort("true", DataType.OBJECT), OutputPort("false", DataType.OBJECT)),
        ),
        NodeType(
            "core.merge",
            1,
            "Merge",
            inputs=(InputPort(multiple=True),),
            outputs=(OutputPort(data_type=DataType.ARRAY),),
        ),
    ]
)
