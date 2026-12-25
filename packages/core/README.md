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
| `failures.py` | Kinds of failures, and what they mean | [Kinds of failures](../../docs/architecture/failure-classification.md) |
| `retries.py` | Retry policies and the next attempt. Not used by the engine yet. | [Retry policy](../../docs/architecture/retry-policy.md) |
| `recovery.py` | How a new run continues one that ended. Not used yet. | [Recovery runs](../../docs/architecture/dead-letter-management.md#recovery-runs) |

Whoever needs the time or a random number has to pass it. A test checks that nothing here reads a clock.

After a change of a format, write the JSON Schemas again, from the root:

```bash
uv run python packages/core/tools/write_schema.py
```

Two test tools can also run for longer. Both print a command that repeats a problem:

```bash
uv run python packages/core/tests/simulation.py --runs 100000 --seed 1 --processes 4
```

```bash
uv run python packages/core/tests/compatibility.py --workflows 20000 --seed 1 --processes 4
```

The second compares format 1 with the accepted release before Phase 2C.1. It needs the history of the repository.
