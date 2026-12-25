"""Write the JSON Schemas in docs/architecture again after a change of a format.

The one of a released format must not change any more.
"""

import json
from pathlib import Path

from pydantic import BaseModel

from flowforge_core.definition import WorkflowDefinition, WorkflowDefinitionV2

FOLDER = Path(__file__).parents[3] / "docs" / "architecture"
FORMATS: dict[str, type[BaseModel]] = {
    "workflow-definition.schema.json": WorkflowDefinition,
    "workflow-definition.v2.schema.json": WorkflowDefinitionV2,
}

if __name__ == "__main__":
    for name, model in FORMATS.items():
        schema = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            **model.model_json_schema(),
        }
        (FOLDER / name).write_text(json.dumps(schema, indent=2) + "\n", encoding="utf-8")
