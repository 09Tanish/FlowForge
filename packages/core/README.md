# Workflow rules

The workflow format, graph validation, and the rules for runs and steps. This package reads no clock,
creates no IDs and contacts nothing: every function depends only on its arguments. It must not import
FastAPI, SQLAlchemy, Redis or `flowforge_shared`. See
[0004](../../docs/decisions/0004-python-workspace.md).

| Module | Contents |
| --- | --- |
| `definition.py` | The format of a workflow. See [workflow definition](../../docs/architecture/workflow-definition.md). |
| `graph.py` | Finds every problem that stops a workflow from being published, and the order of its nodes |
| `run.py` | States of runs and steps, and what happens next in a run |
