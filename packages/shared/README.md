# Shared code

Settings, logging, database access, tables and the storage of runs, for every Python process. The API uses it
today, the engine will use it next. Code that only one process needs stays with that process.

Workflow rules don't belong here. They go to `packages/core`, which has no input or output: see
[0004](../../docs/decisions/0004-python-workspace.md).
