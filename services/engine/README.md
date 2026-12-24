# Engine

Executes workflow runs. One program with two roles, chosen by `ENGINE_ROLE`:

- `orchestrator` starts runs, gives up lost attempts and sends ready steps to Redis. One is active at a time.
- `worker` receives steps, claims them in PostgreSQL and executes them. Any number may run.

Without a role it is both, for development:

```bash
uv run --env-file .env python -m flowforge_engine
```

PostgreSQL holds the truth. Redis only delivers. Read [execution engine](../../docs/architecture/execution-engine.md) first, then
[distributed workers](../../docs/architecture/distributed-workers.md). They lead to delivery, claiming, leases, recovery, nodes and errors.
