# FlowForge

A distributed workflow automation platform with its own orchestration and execution engine. It is
built in six reviewed phases.

**Current state: Phase 1 is complete, and Phase 2, distributed execution, is in progress.** The API saves, validates and publishes
workflows. One orchestrator and any number of workers execute them, share the steps through Redis, and continue after a crash of any
of them. The web interface builds, publishes and runs workflows in a [visual builder](docs/development/builder.md), [schedules](docs/development/web.md) them, and shows executions
and failures. See the
[roadmap](docs/ROADMAP.md) and [project status](docs/PROJECT_STATUS.md).

## Run it

You need Docker Engine 25 or newer with Compose v2.
Current Docker Desktop versions include both.

```bash
cp .env.example .env
```

```bash
docker compose up --build
```

With more workers:

```bash
docker compose up --build --scale worker=4
```

| What              | Where                                 |
| ----------------- | ------------------------------------- |
| Web interface     | http://localhost:3000                 |
| API documentation | http://localhost:8000/docs            |
| Liveness          | http://localhost:8000/api/v1/health   |
| Readiness         | http://localhost:8000/api/v1/ready    |
| Workers and queue | http://localhost:8000/api/v1/operations |

If a port is taken, change it in `.env`. [Setup](docs/development/setup.md) explains each setting.

## Repository

| Path                | Contents                                                       |
| ------------------- | -------------------------------------------------------------- |
| `apps/api`          | FastAPI application and database migrations                    |
| `apps/web`          | Next.js interface                                              |
| `services/engine`   | Executes runs: one program for the orchestrator and the workers |
| `services/scheduler` | Planned (description only)                                    |
| `packages/core`     | Workflow format and rules, without a database                  |
| `packages/shared`   | Settings, logging, tables and run storage for every Python process |
| `infrastructure/`   | Optional monitoring with Prometheus                            |
| `tests/integration` | Tests against real PostgreSQL and Redis containers             |
| `tests/demos`       | Demonstrations against a stack of their own                    |
| `tests/benchmarks`  | Measures complete runs                                         |
| `tests/e2e`         | Browser tests against the full stack                           |
| `docs/`             | Architecture, decisions and development guides                 |

## Documentation

- [System overview](docs/architecture/system-overview.md)
- [Service responsibilities](docs/architecture/service-responsibilities.md)
- [Data flow](docs/architecture/data-flow.md)
- [Workflow definition](docs/architecture/workflow-definition.md), [versions](docs/architecture/workflow-versioning.md)
- [Node contracts](docs/architecture/node-contracts.md)
- [Graph validation](docs/architecture/graph-validation.md)
- [Execution planning](docs/architecture/execution-planning.md), [state machines](docs/architecture/state-machines.md),
  [branches and failures](docs/architecture/failure-semantics.md)
- [Execution engine](docs/architecture/execution-engine.md): [claiming](docs/architecture/task-claiming.md),
  [leases](docs/architecture/execution-leases.md), [crash recovery](docs/architecture/crash-recovery.md),
  [nodes](docs/architecture/node-execution.md), [cancellation](docs/architecture/cancellation.md) and
  [errors](docs/architecture/error-handling.md)
- [Redis delivery](docs/architecture/redis-delivery.md): [messages](docs/architecture/message-contracts.md),
  [dispatch](docs/architecture/dispatch-reconciliation.md), [consumer groups](docs/architecture/consumer-groups.md),
  [backpressure](docs/architecture/backpressure.md) and [failures](docs/architecture/delivery-failure-matrix.md)
- [Distributed workers](docs/architecture/distributed-workers.md): [ownership](docs/architecture/dispatcher-ownership.md),
  [claiming](docs/architecture/distributed-claiming.md), [registry](docs/architecture/worker-registry.md),
  [heartbeats](docs/architecture/worker-heartbeats.md), [shutdown](docs/architecture/graceful-shutdown.md) and
  [recovery](docs/architecture/distributed-recovery.md)
- Demonstrations with real runs: [recovery runs](docs/demonstrations/phase-2c4.md), [failures and reviews](docs/demonstrations/phase-2c3.md), [retries](docs/demonstrations/phase-2c2.md), [distributed workers](docs/demonstrations/phase-2b.md), [delivery](docs/demonstrations/phase-2a.md),
  [engine](docs/demonstrations/phase-1c.md)
- Benchmarks: [fairness after an outage](docs/benchmarks/phase-2c5.md), [recovery runs](docs/benchmarks/phase-2c4.md), [list of failures](docs/benchmarks/phase-2c3.md), [retries](docs/benchmarks/phase-2c2.md), [distributed workers](docs/benchmarks/phase-2b.md), [recovery in busy runs](docs/benchmarks/f24-recovery.md), [delivery](docs/benchmarks/phase-2a.md),
  [engine](docs/benchmarks/phase-1c-engine.md), [core](docs/benchmarks/phase-1b.md)
- [Database schema](docs/architecture/database-schema.md), [workflow persistence](docs/architecture/workflow-persistence.md),
  [run persistence](docs/architecture/run-persistence.md), [transactions](docs/architecture/transaction-boundaries.md)
- [Workflows API](docs/api/workflows.md), [runs API](docs/api/runs.md), [failures API](docs/api/failures.md), [recovery API](docs/api/recovery.md) and [operations API](docs/api/operations.md), [credentials API](docs/api/credentials.md), [webhooks API](docs/api/webhooks.md) and [connectors](docs/architecture/connectors.md)
- [Technology decisions](docs/architecture/technology-decisions.md)
- [Workflow builder](docs/development/builder.md)
- [Schedules, executions, sign-in and users in the web interface](docs/development/web.md)
- [Setup](docs/development/setup.md), [testing](docs/development/testing.md) and
  [contributing](docs/development/contributing.md)
- [Known issues](docs/KNOWN_ISSUES.md)
- [Retries and recovery of failed runs](docs/decisions/0011-retries-and-terminal-failures.md): [policies](docs/architecture/retry-policy.md) and their
  [execution](docs/architecture/retry-scheduling.md) are built, but [switched off](docs/architecture/phase-2c-readiness.md#the-switch). The [list of failures with reviews](docs/architecture/dead-letter-management.md) works.
  [Recovery runs](docs/architecture/linked-recovery.md) continue a failed run: [links](docs/architecture/recovery-lineage.md), [safety](docs/architecture/recovery-safety.md). They are switched off as well.
