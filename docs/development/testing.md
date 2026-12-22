# Testing

| Suite | Needs | Covers |
| --- | --- | --- |
| `packages/core/tests` | Nothing | Workflow format, node contracts, validation, graph algorithms, planning, random workflows and runs |
| `packages/shared/tests` | Nothing | Logging of failures outside a request |
| `apps/api/tests` | Nothing | Endpoints without a database, request checks, configuration, errors, logging, timeouts, request IDs, CORS |
| `apps/web/tests` | Nothing | Rendering, navigation, API client, loading and error states |
| `tests/integration` | Docker | Workflows, versions, runs and their storage, constraints, rollback, simultaneous requests, migrations, real connections, simultaneous upgrades, stopped and hung dependencies, recovery, shutdown |
| `tests/e2e` | A running stack | Startup, browser-to-API calls, navigation, themes, small screens |

## Python, from the root

```bash
uv run ruff check .
```

```bash
uv run ruff format --check .
```

```bash
uv run mypy
```

```bash
uv run pytest
```

Coverage of the core, which has to stay at 95 % or more including branches:

```bash
uv run pytest packages/core --cov=flowforge_core --cov-branch --cov-report=term-missing --cov-fail-under=95
```

The [benchmark](../benchmarks/phase-1b.md) isn't part of the tests, because its times depend on the machine.

## Integration, from the root

```bash
uv run pytest tests/integration
```

This builds the API image and starts a separate Compose project, `flowforge-test`, on ports 15433,
16380 and 18000. It removes that project and its volumes afterwards. Your development data,
containers and image aren't touched. The tests really stop, restart and freeze PostgreSQL and Redis.

Most tests of workflows and runs start the API inside the test process, but always with the real PostgreSQL. This
lets them break something in the middle of a transaction. Restarts and logs are tested with the container.

## Frontend, from `apps/web`

```bash
npm run lint
```

```bash
npm run format:check
```

```bash
npm run typecheck
```

```bash
npm test
```

## End-to-end

From the root:

```bash
docker compose up --build --wait
```

Then from `tests/e2e`:

```bash
npm ci
```

```bash
npm run typecheck
```

```bash
npx playwright install chromium
```

```bash
npm test
```

Set `E2E_BASE_URL` to test another address.

## CI

`.github/workflows/ci.yml` runs all of this for every pull request and every push to `main`. A failing
check is fixed, not disabled.
