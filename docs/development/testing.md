# Testing

| Suite | Needs | Covers |
| --- | --- | --- |
| `packages/core/tests` | Nothing | Workflow format, node contracts, validation, graph algorithms, planning, random workflows and runs |
| `packages/shared/tests` | Nothing | Logging of failures outside a request, limits of commands to Redis |
| `services/engine/tests` | Nothing | Messages, handlers, checks of data, limits, the loop, the cache, the end of a leadership, settings |
| `apps/api/tests` | Nothing | Endpoints without a database, request checks, configuration, errors, logging, timeouts, request IDs, CORS |
| `apps/web/tests` | Nothing | Rendering, navigation, API client, loading and error states |
| `tests/integration` | Docker | Workflows, versions, runs and their storage, constraints, rollback, simultaneous requests, migrations, real connections, simultaneous upgrades, stopped and hung dependencies, recovery, shutdown |
| `tests/integration/test_engine_*.py` | Docker | Real runs, claims, fairness, leases, [recovery in runs that are always in use](../reviews/f24-lock-starvation.md), cancellation, engines that kill themselves at chosen points, killed containers, database outages, hanging handlers, missing node types |
| `tests/integration/test_delivery_*.py` | Docker | [Failures between PostgreSQL and Redis](../architecture/delivery-failure-matrix.md), limits of the connection, backpressure, fairness |
| `tests/integration/test_distributed_*.py` | Docker | Several orchestrators and workers as processes: [leadership](../architecture/dispatcher-ownership.md#proof), [sharing the work](../architecture/distributed-claiming.md#proof), [every way to disappear](../architecture/distributed-recovery.md#failure-matrix), recovery while up to 8 workers use one run, and the same with containers |
| `tests/integration/test_engine_retries.py`, `test_distributed_retries.py` | Docker | [Retries and deadlines](../architecture/retry-scheduling.md) with nodes that exist only in the tests: every way a failure can end, waking, parked runs, busy runs, crashes at each point, outages of both services |
| `tests/integration/test_engine_fairness.py` | Docker | New runs beside very many due retries: [places and turns](../architecture/retry-scheduling.md#storms-and-fairness), and that neither kind starves |
| `tests/integration/test_workflow_formats.py` | Docker | Format 2, [the switch](../architecture/phase-2c-readiness.md#the-switch), old workers, and what the API shows of a waiting step |
| `tests/integration/test_recovery_runs.py`, `test_distributed_recovery_runs.py` | Docker | [Recovery runs](../architecture/linked-recovery.md#proof): what is reused, confirmations, chains, simultaneous requests, damaged data, lost connections, old engines, crashes |
| `tests/integration/test_failed_runs.py` | Docker | [List of failures and reviews](../api/failures.md): filters, pages, simultaneous reviews, all attempts of a step |
| `tests/integration/test_worker_*.py` | Docker | [Stopping in time](../architecture/graceful-shutdown.md#proof), also during outages, and the [registry](../architecture/worker-registry.md#proof) |
| `tests/integration/test_metrics_*.py` | Docker | [Metrics](../architecture/metrics.md): every one of them compared with PostgreSQL or a known event, [listed here](../reviews/phase-2d1-metric-tests.md), and the optional Compose file |
| `tests/e2e` | A running stack | Sign-in, roles, users and the audit log, credentials, webhooks, HTTP and data nodes, the dashboard, startup, browser-to-API calls, navigation, themes, small screens, real runs from the list to the data of a step |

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

The benchmarks of the [core](../benchmarks/phase-1b.md), the [engine](../benchmarks/phase-1c-engine.md) and the engine
[under load](../benchmarks/phase-1-load.md), of the [delivery](../benchmarks/phase-2a.md), of [several workers](../benchmarks/phase-2b.md), of
[recovery in busy runs](../benchmarks/f24-recovery.md), of the [rules for retries](../benchmarks/phase-2c1.md), of [retries](../benchmarks/phase-2c2.md), of the [list of failures](../benchmarks/phase-2c3.md) of [recovery runs](../benchmarks/phase-2c4.md) and of [fairness after an outage](../benchmarks/phase-2c5.md) aren't part of the tests, because their times depend on the machine.

## Integration, from the root

```bash
uv run pytest tests/integration
```

This builds the API image and starts a separate Compose project, `flowforge-test`, on ports 15433,
16380 and 18000. It removes that project and its volumes afterwards. Your development data,
containers and image aren't touched. The tests really stop, restart and freeze PostgreSQL and Redis. Tests that lose the data of
Redis use one more container, `flowforge-test-disposable` on port 17380, which keeps nothing.

To run two parts at the same time, give each a number. It gets its own project and ports, moved by that number:

```bash
TEST_SLOT=1 uv run pytest tests/integration/test_engine_recovery.py
```

The complete suite takes about 12 minutes on a machine with four cores. The tests with several processes start real orchestrators and workers, end them with `SIGKILL`
or freeze them, and read their logs: see `tests/integration/processes.py`.

If a test fails, the logs of the containers are saved in `test-results/`.

Most tests of workflows and runs start the API inside the test process, but always with the real PostgreSQL. This
lets them break something in the middle of a transaction. Restarts and logs are tested with the container.

## Demonstrations, from the root

```bash
uv run python tests/demos/demonstrate.py --keep
```

This starts its own project, `flowforge-demo`, executes six workflows through the public API, one of them with a
killed engine, and prints a report like [this one](../demonstrations/phase-1c.md). Look at the runs on
http://localhost:13000, then remove everything:

```bash
uv run python tests/demos/demonstrate.py --remove
```

A second script damages the Redis of the same stack: [repeated messages and complete losses](../demonstrations/phase-2a.md). It
has the same options:

```bash
uv run python tests/demos/deliver.py
```

A third one starts several workers, ends and adds some, and interrupts PostgreSQL and Redis: [distributed workers](../demonstrations/phase-2b.md). Letters choose
some of its ten demonstrations:

```bash
uv run python tests/demos/distribute.py C J
```

A fourth one calls a real service that refuses, with a type of node that exists only there: [retries and deadlines](../demonstrations/phase-2c2.md), and
[failed runs with reviews](../demonstrations/phase-2c3.md). It opens the switch for its own stack only, and has the same options and eight letters:

```bash
uv run python tests/demos/retry.py
```

A fifth one, with the same options and ten letters, continues failed runs in the same stack: [recovery runs](../demonstrations/phase-2c4.md).

```bash
uv run python tests/demos/recover.py
```

The last one repeats [the whole update from milestone 2B](../reviews/phase-2c4-verification.md#the-update-from-2b) with containers of three releases. It needs a checkout of each old one, which
its first lines explain, so it isn't part of CI.

```bash
uv run python tests/demos/upgrade.py /path/to/2b /path/to/2c3
```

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

The tests run with sign-in **on**, as `.env.example` has it. Before them, `global-setup.ts` makes an administrator of its own with
`docker compose exec api python -m flowforge_api create-admin`, so run them where `docker compose` reaches that stack. Every test signs in
anew, because the refresh cookie changes with each use. Use the same host name for the interface and the API (`localhost`): the cookie is
`SameSite=Strict`. A test fails if the browser blocks anything because of the Content-Security-Policy.

The tests of credentials, webhooks and HTTP nodes need two lines in `.env` before the stack starts: a `CREDENTIALS_KEY` of your own
(see [credentials](../api/credentials.md#the-key)) and `CONNECTOR_ALLOWED_PRIVATE_HOSTS=api`. `global-setup.ts` starts a small service
in the API's container, port 9999, which the workers call. No test calls a real service.

From the root. The tests of schedules need the scheduler:

```bash
docker compose --profile scheduling up --build --wait
```

Then from `tests/e2e`:

```bash
npm ci
```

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
npx playwright install chromium
```

```bash
npm test
```

Set `E2E_BASE_URL` and `E2E_API_URL` to test other addresses. The tests leave their workflows and runs behind.

Continuing a run needs a stack with the [switch](../architecture/phase-2c-readiness.md#the-switch) open, which must be a throwaway one:

```bash
E2E_RECOVERY=1 npm test
```

## CI

`.github/workflows/ci.yml` runs all of this for every pull request and every push to `main`. A failing
check is fixed, not disabled.
