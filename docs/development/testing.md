# Testing

| Suite | Needs | Covers |
| --- | --- | --- |
| `apps/api/tests` | Nothing | Endpoints, configuration, errors, logging, timeouts, request IDs, CORS |
| `apps/web/tests` | Nothing | Rendering, navigation, API client, loading and error states |
| `tests/integration` | Docker | Real connections, migrations, stopped and hung dependencies, recovery, shutdown |
| `tests/e2e` | A running stack | Startup, browser-to-API calls, navigation, themes, small screens |

## Backend, from `apps/api`

```bash
uv run ruff check ../.. && uv run ruff format --check ../..
```

```bash
uv run mypy flowforge_api migrations tests
```

```bash
uv run pytest
```

## Integration, from `apps/api`

```bash
uv run pytest -c pyproject.toml ../../tests/integration
```

This builds the API image and starts a separate Compose project, `flowforge-test`, on ports 15433,
16380 and 18000. It removes that project and its volumes afterwards. Your development data,
containers and image aren't touched. The tests really stop, restart and freeze PostgreSQL and Redis.

## Frontend, from `apps/web`

```bash
npm run lint && npm run format:check && npm run typecheck && npm test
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
npx playwright install chromium
```

```bash
npm test
```

Set `E2E_BASE_URL` to test another address.

## CI

`.github/workflows/ci.yml` runs all of this for every pull request and every push to `main`. A failing
check is fixed, not disabled.
