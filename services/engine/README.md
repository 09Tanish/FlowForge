# Engine

Executes workflow runs. One process with an orchestrator, which starts runs and gives up lost attempts, and a
worker, which claims steps and executes them. PostgreSQL is all they share.

```bash
uv run --env-file .env python -m flowforge_engine
```

Read [execution engine](../../docs/architecture/execution-engine.md) first. It leads to claiming, leases, recovery,
nodes and errors.
