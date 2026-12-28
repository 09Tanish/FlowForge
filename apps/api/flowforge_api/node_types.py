"""The contracts of all node types, so that the workflow builder needs no copy of them."""

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from flowforge_core.builtin import BUILTIN_TYPES
from flowforge_core.contracts import DataType, NodeType
from flowforge_core.failures import FailureCode

router = APIRouter(prefix="/node-types", tags=["node types"])


class InputPortResponse(BaseModel):
    name: str
    data_type: DataType
    required: bool = Field(description="The step is skipped if nothing arrives here")
    multiple: bool = Field(description="Accepts several connections, and then receives a list")


class OutputPortResponse(BaseModel):
    name: str
    data_type: DataType


class NodeTypeResponse(BaseModel):
    name: str
    version: int
    title: str
    description: str
    is_start: bool
    is_latest: bool
    repeatable: bool = Field(description="Whether executing it twice does no harm")
    inputs: list[InputPortResponse]
    outputs: list[OutputPortResponse]
    settings_schema: dict[str, Any] = Field(description="JSON Schema of the settings")
    retryable_failures: list[FailureCode]


class NodeTypeList(BaseModel):
    items: list[NodeTypeResponse]


def _describe(node_type: NodeType, *, is_latest: bool) -> NodeTypeResponse:
    return NodeTypeResponse(
        name=node_type.name,
        version=node_type.version,
        title=node_type.title,
        description=node_type.description,
        is_start=node_type.is_start,
        is_latest=is_latest,
        repeatable=node_type.repeatable,
        inputs=[InputPortResponse(**vars(port)) for port in node_type.inputs],
        outputs=[OutputPortResponse(**vars(port)) for port in node_type.outputs],
        settings_schema=node_type.settings.model_json_schema(),
        retryable_failures=sorted(node_type.retryable_failures),
    )


@router.get("", summary="List all node types with their ports and settings")
async def list_node_types() -> NodeTypeList:
    return NodeTypeList(
        items=[
            _describe(node_type, is_latest=node_type is BUILTIN_TYPES.latest(name))
            for name in BUILTIN_TYPES.names
            for node_type in BUILTIN_TYPES.versions(name).values()
        ]
    )
