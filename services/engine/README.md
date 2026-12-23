# Engine

Executes workflow runs. One process with an orchestrator, which starts runs and gives up lost attempts, a
dispatcher, which sends ready steps to Redis, and a worker, which receives, claims and executes them. PostgreSQL holds
the truth. Redis only delivers.

```bash
uv run --env-file .env python -m flowforge_engine
```

Read [execution engine](../../docs/architecture/execution-engine.md) first. It leads to delivery, claiming, leases, recovery,
nodes and errors.
