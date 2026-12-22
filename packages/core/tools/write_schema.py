"""Write docs/architecture/workflow-definition.schema.json again after a change of the format."""

import json
from pathlib import Path

from flowforge_core.definition import WorkflowDefinition

TARGET = Path(__file__).parents[3] / "docs" / "architecture" / "workflow-definition.schema.json"

if __name__ == "__main__":
    schema = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        **WorkflowDefinition.model_json_schema(),
    }
    TARGET.write_text(json.dumps(schema, indent=2) + "\n", encoding="utf-8")
