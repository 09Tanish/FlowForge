import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel, ConfigDict, ValidationError

from flowforge_core.definition import WorkflowDefinition
from flowforge_core.graph import NodeType, execution_order, find_problems

NODE = {"id": "a", "type": "example.fetch", "type_version": 1, "name": "A"}
DOCUMENT = Path(__file__).parents[3] / "docs" / "architecture" / "workflow-definition.md"


def parse(**changes: Any) -> WorkflowDefinition:
    text = json.dumps({"schema_version": 1, "nodes": [NODE], **changes})
    return WorkflowDefinition.model_validate_json(text)


def test_a_definition_survives_being_saved() -> None:
    node = {**NODE, "name": "Größe → 📦", "settings": {"deep": [{"x": None}, 1.5, True]}}
    original = parse(nodes=[node], metadata={"n8n": {"active": False}})
    assert WorkflowDefinition.model_validate_json(original.model_dump_json()) == original


@pytest.mark.parametrize(
    "changes",
    [
        {"schema_version": 2},
        {"unknown": 1},
        {"nodes": [{**NODE, "unknown": 1}]},
        {"nodes": [{**NODE, "id": ""}]},
        {"nodes": [{**NODE, "id": "a b"}]},
        {"nodes": [{**NODE, "id": "a\n"}]},
        {"nodes": [{**NODE, "id": "a" * 65}]},
        {"nodes": [{**NODE, "type": "Example..fetch"}]},
        {"nodes": [{**NODE, "type_version": 0}]},
        {"nodes": [{**NODE, "name": ""}]},
        {"nodes": [{**NODE, "name": "null \0 character"}]},
        {"nodes": [{**NODE, "settings": {"list": [float("nan")]}}]},
        {"nodes": [{**NODE, "settings": {"x": float("inf")}}]},
        {"nodes": [{**NODE, "settings": {"key \0": 1}}]},
        {"metadata": {"deep": [{"x": "null \0 character"}]}},
        {"nodes": [NODE] * 501},
    ],
)
def test_refuses_what_is_malformed_or_cannot_be_stored(changes: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        parse(**changes)


def test_refuses_incomplete_unicode() -> None:
    with pytest.raises(ValidationError):
        WorkflowDefinition.model_validate({"schema_version": 1, "metadata": {"x": "\ud800"}})


def test_errors_do_not_repeat_settings() -> None:
    with pytest.raises(ValidationError) as caught:
        parse(nodes=[{**NODE, "settings": {"key": "hunter2 \0"}}])
    assert "hunter2" not in str(caught.value)


class Condition(BaseModel):
    model_config = ConfigDict(extra="forbid")
    field: str
    above: float


class NoSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")


def test_the_documented_example_can_run() -> None:
    match = re.search(r"```json\n(.*?)```", DOCUMENT.read_text(encoding="utf-8"), re.DOTALL)
    assert match
    definition = WorkflowDefinition.model_validate_json(match[1])
    types = [
        NodeType("example.fetch", 1, NoSettings),
        NodeType("example.condition", 1, Condition, outputs=frozenset({"true", "false"})),
    ]
    assert find_problems(definition, {(t.name, t.version): t for t in types}) == []
    assert execution_order(definition) == ["orders", "is_large", "review", "archive"]


def test_the_rules_do_not_depend_on_frameworks_or_the_clock() -> None:
    script = """
import sys, pkgutil, importlib, flowforge_core
for module in pkgutil.iter_modules(flowforge_core.__path__):
    importlib.import_module(f"flowforge_core.{module.name}")
banned = "fastapi starlette sqlalchemy asyncpg redis flowforge_shared flowforge_api".split()
print(*(sys.modules.keys() & banned))
"""
    loaded = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, check=True, timeout=30
    )
    assert loaded.stdout.strip() == ""
    sources = Path(__file__).parents[1].glob("flowforge_core/*.py")
    imports = re.findall(r"^(?:from|import) (\w+)", "\n".join(map(Path.read_text, sources)), re.M)
    assert not {"time", "datetime", "random", "uuid", "os", "socket", "asyncio"} & set(imports)
