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

The start order is PostgreSQL and Redis, then migrations, the API, the engine and the web interface. Data is kept
in Docker volumes. `docker compose down` keeps them. **`docker compose down --volumes` deletes the
data.**

## Settings

| Variable | Meaning |
| --- | --- |
| `ENVIRONMENT` | `development`, `test` or `production`. Production refuses the example passwords. |
| `LOG_LEVEL` | `DEBUG`, `INFO`, `WARNING` or `ERROR` |
| `API_PORT`, `WEB_PORT` | Ports on your machine |
| `CORS_ORIGINS` | Browser origins that may call the API, separated by commas. No trailing slash. |
| `NEXT_PUBLIC_API_URL` | Where the browser finds the API. Rebuild after changing it. |
| `POSTGRES_*`, `REDIS_*` | Connection details. In containers, host and port are set by Compose. |
| `ENGINE_*` | See [execution engine](../architecture/execution-engine.md#settings). Those of the delivery through Redis are in [Redis delivery](../architecture/redis-delivery.md#settings). `.env.example` lists what Compose passes on. |
| `DEPENDENCY_TIMEOUT_SECONDS` | Limit for each connection attempt, each command to Redis as a whole, each readiness check and closing a connection. Default 2. |
| `DATABASE_TIMEOUT_SECONDS` | Limit for one transaction of the API or the engine in PostgreSQL, including waiting for a lock. Default 10. |
| `SHUTDOWN_TIMEOUT_SECONDS` | Time for open requests to finish. Default 10. |

Compose doesn't pass on the last three, so containers use the defaults. If you change `WEB_PORT`, also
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

Engine, from the root:

```bash
uv run --env-file .env python -m flowforge_engine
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
