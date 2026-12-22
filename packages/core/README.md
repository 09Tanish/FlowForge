# Workflow rules

What a workflow is, whether it can run, and what happens next in a run. Every function depends only on its
arguments: this package reads no clock or file, creates no IDs and contacts nothing. It must not import
FastAPI, SQLAlchemy, Redis or `flowforge_shared`. See
[0004](../../docs/decisions/0004-python-workspace.md).

| Module | Contents | Explained in |
| --- | --- | --- |
| `definition.py`, `json_values.py`, `serialization.py` | The format, and reading and writing it | [Workflow definition](../../docs/architecture/workflow-definition.md) |
| `contracts.py`, `builtin.py` | Node types and their ports | [Node contracts](../../docs/architecture/node-contracts.md) |
| `validation.py`, `issues.py`, `graph.py` | Everything that is wrong with a workflow | [Graph validation](../../docs/architecture/graph-validation.md) |
| `states.py` | Legal states and changes | [State machines](../../docs/architecture/state-machines.md) |
| `planning.py` | Decisions about a run | [Execution planning](../../docs/architecture/execution-planning.md) |

After a change of the format, write the JSON Schema again, from the root:

```bash
uv run python packages/core/tools/write_schema.py
```
