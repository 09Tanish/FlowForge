# Setup

## Everything in Docker

You need Docker Engine 25 or newer with Compose v2.
Current Docker Desktop versions include both.

```bash
cp .env.example .env
```

```bash
docker compose up --build
```

The start order is PostgreSQL and Redis, then migrations, then the API, the orchestrator and the worker, and at last the web
interface. Data is kept in Docker volumes. `docker compose down` keeps them. **`docker compose down --volumes` deletes the
data.**

More [workers](../architecture/distributed-workers.md), in place of the one that Compose starts by default:

```bash
docker compose up --build --scale worker=4
```

What they are doing is at http://localhost:8000/api/v1/operations. See the [operations API](../api/operations.md).

[Schedules](../api/schedules.md) create runs only while the [scheduler](../architecture/scheduling.md) runs. It isn't part
of the usual start:

```bash
docker compose --profile scheduling up --build
```

**Create the first user** once the containers run. It asks for a password, which has to be replaced at the first
sign-in:

```bash
docker compose exec api python -m flowforge_api create-admin maria
```

**If you ran an earlier version**, copy the new settings from `.env.example` to `.env`, and add `--remove-orphans` once. The service `engine` has become `orchestrator` and `worker`, and Compose doesn't
remove the old container by itself.

## Settings

| Variable | Meaning |
| --- | --- |
| `ENVIRONMENT` | `development`, `test` or `production`. Production refuses the example passwords. |
| `LOG_LEVEL` | `DEBUG`, `INFO`, `WARNING` or `ERROR` |
| `API_PORT`, `WEB_PORT` | Ports on your machine |
| `CORS_ORIGINS` | Browser origins that may call the API, separated by commas. No trailing slash. |
| `NEXT_PUBLIC_API_URL` | Where the browser finds the API. Rebuild after changing it. |
| `POSTGRES_*`, `REDIS_*` | Connection details. In containers, host and port are set by Compose. |
| `API_RETRIES_ENABLED` | Accepts workflows in format 2, with retries and a deadline, and continues failed runs. `false`, and [should stay so](../KNOWN_ISSUES.md) until it is released. |
| `API_AUTH_ENABLED`, `API_AUTH_SECRET`, `API_COOKIE_SECURE`, `API_REQUESTS_PER_MINUTE` | Sign-in and limits. See [security](../architecture/security.md#settings). |
| `SCHEDULER_POLL_SECONDS` | The longest pause of the scheduler, at most 5 seconds. See [scheduler](../../services/scheduler/README.md). |
| `RETENTION_ENABLED` | `true`: the scheduler [deletes old data](../architecture/retention.md). Default `false`. |
| `CREDENTIALS_KEY`, `CREDENTIALS_OLD_KEY` | Encrypt [credentials](../api/credentials.md#the-key) and webhook secrets. Empty: both are off. |
| `CONNECTOR_ALLOWED_PRIVATE_HOSTS` | Hosts in private or local networks that [HTTP nodes](../architecture/connectors.md#what-may-be-reached) may reach. Empty: none. |
| `ENGINE_*` | See [execution engine](../architecture/execution-engine.md#settings). Those of the delivery through Redis are in [Redis delivery](../architecture/redis-delivery.md#settings). `.env.example` lists what Compose passes on. |
| `ENGINE_DATABASE_POOL_SIZE` | Connections of each worker to PostgreSQL. Outside Docker it is `DATABASE_POOL_SIZE`. PostgreSQL accepts 100 [from all processes together](../architecture/distributed-workers.md#limits-of-everything). |
| `DEPENDENCY_TIMEOUT_SECONDS` | Limit for each connection attempt, each command to Redis as a whole, each readiness check and closing a connection. Default 2. |
| `DATABASE_TIMEOUT_SECONDS` | Limit for one transaction of the API or the engine in PostgreSQL, including waiting for a lock. Default 10. |
| `SHUTDOWN_TIMEOUT_SECONDS` | Time for open requests to finish. Default 10. |
| `METRICS_PORT`, `METRICS_HOST` | Where a process outside Docker shows its numbers. No port: switched off. See [monitoring](monitoring.md). |
| `PROMETHEUS_PORT` | Port of Prometheus on your machine, if you start it. See [monitoring](monitoring.md). |
| `GRAFANA_PORT` | The same for Grafana |

Compose doesn't pass on the three limits in seconds and `METRICS_*`, so containers use the defaults. If you change `WEB_PORT`, also
change `CORS_ORIGINS`. If you change `API_PORT`, also change `NEXT_PUBLIC_API_URL`.

PostgreSQL reads its password only when its volume is first created. Changing `POSTGRES_PASSWORD` later
needs either an `ALTER ROLE` or a new volume.

An invalid setting stops the API at once, with a log line that names the setting and not its value.

## Running the apps outside Docker

You need [uv](https://docs.astral.sh/uv/) and Node.js 24. Start only the data services:

```bash
docker compose up -d --wait postgres redis
```

API, from the root:

```bash
uv sync
```

```bash
uv run --env-file .env alembic -c apps/api/alembic.ini upgrade head
```

```bash
uv run --env-file .env uvicorn flowforge_api.main:create_app --factory --reload --reload-dir apps/api --reload-dir packages --no-access-log
```

Engine, from the root. It is an orchestrator and a worker in one process:

```bash
uv run --env-file .env python -m flowforge_engine
```

For separate processes, set the role. Each worker needs a name of its own only so that people can tell them apart:

```bash
ENGINE_ROLE=orchestrator uv run --env-file .env python -m flowforge_engine
```

```bash
ENGINE_ROLE=worker ENGINE_WORKER_NAME=first uv run --env-file .env python -m flowforge_engine
```

Scheduler, only for [schedules](../api/schedules.md):

```bash
uv run --env-file .env python -m flowforge_scheduler
```

Web, from `apps/web`:

```bash
npm ci
```

```bash
npm run dev
```

The web app outside Docker uses `http://localhost:8000` unless `NEXT_PUBLIC_API_URL` is set in the
shell or in `apps/web/.env.local`.

## Adding a migration

From the root, once a model has changed:

```bash
uv run --env-file .env alembic -c apps/api/alembic.ini revision --autogenerate --rev-id 0002 -m "describe the change"
```

Read the result before you commit it, and import new model modules in
`apps/api/migrations/env.py`. Simultaneous upgrades wait for each other.
