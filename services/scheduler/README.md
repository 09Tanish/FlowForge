# Scheduler

Creates the runs of [schedules](../../docs/api/schedules.md) when they are due, and [deletes old data](../../docs/architecture/retention.md) if that is switched on. It needs PostgreSQL, and no Redis.
How it works: [scheduling](../../docs/architecture/scheduling.md).

```bash
docker compose --profile scheduling up --build
```

Outside Docker, from the root:

```bash
uv run --env-file .env python -m flowforge_scheduler
```

| Variable | Meaning |
| --- | --- |
| `API_RETRIES_ENABLED` | The same value as for the API. `false`: versions in format 2 are refused. |
| `SCHEDULER_POLL_SECONDS` | The longest pause between two looks. Default and at most 5. |
| `RETENTION_ENABLED` | Default `false`. `true` deletes old data, which can't be undone. |
| `DATABASE_POOL_SIZE` | Default 1: it handles one occurrence after another. |
| `POSTGRES_*`, `LOG_LEVEL`, `DATABASE_TIMEOUT_SECONDS`, `DEPENDENCY_TIMEOUT_SECONDS` | As for [the other processes](../../docs/development/setup.md#settings) |
| `SCHEDULER_HEALTH_DIRECTORY` | Where the container notes that it works, for its health check |

It stops on `SIGTERM` or `SIGINT`, after the occurrence that it is handling.
