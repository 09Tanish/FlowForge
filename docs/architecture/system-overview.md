# System overview

## Implemented

```mermaid
flowchart LR
  browser["Browser"] -->|"pages"| web["Web<br/>Next.js"]
  browser -->|"JSON over HTTP, /api/v1"| api["API<br/>FastAPI"]
  migrate["Migration job<br/>Alembic, runs once"] --> pg[("PostgreSQL")]
  api -->|"workflows, versions, runs"| pg
  api -->|"readiness check"| redis[("Redis")]
  orchestrator["Orchestrator and dispatcher<br/>one is active"] -->|"starts runs, recovers steps"| pg
  orchestrator -->|"hints about ready steps"| redis
  redis --> workers["Workers<br/>1 to N"]
  workers -->|"claims, results, heartbeats"| pg
```

The browser calls the API directly, so the API allows only the origins in `CORS_ORIGINS`. The API can
start and stay up without its dependencies. `/api/v1/health` then still answers 200, and
`/api/v1/ready` answers 503 and names what is down. The tables are in [database schema](database-schema.md). The
[engine](execution-engine.md) executes runs, with one active orchestrator and any number of [workers](distributed-workers.md). They and the API meet
only in PostgreSQL. [Redis](redis-delivery.md) carries hints from the dispatcher to the workers.

## Planned

Dashed parts don't exist yet. The scheduler comes with milestone 2E, and nodes that reach other services with Phase 4.

```mermaid
flowchart LR
  browser["Browser"] --> web["Web"]
  browser --> api["API"]
  api --> pg[("PostgreSQL<br/>source of truth")]
  api -->|"readiness check"| redis[("Redis Streams<br/>task delivery")]
  scheduler["Scheduler"] -.-> pg
  orchestrator["Orchestrator<br/>and dispatcher"] --> pg
  orchestrator --> redis
  redis --> workers["Workers<br/>1 to N"]
  workers --> pg
  workers -.-> external["External services"]
  classDef planned stroke-dasharray: 5 5
  class scheduler,external planned
```

## Principles

| Principle | What it means here |
| --- | --- |
| PostgreSQL is the source of truth | Definitions, runs and step results live there. Redis can be emptied and rebuilt from it. |
| Redis Streams delivers tasks | It carries references to work, not the only copy of anything. |
| Workers scale independently | They keep no local state, so adding or losing one is safe. |
| Definitions are versioned | Publishing creates a new immutable version. |
| Runs use published versions | Editing a workflow never changes a run in progress. |
| Delivery is at least once | The same task can arrive twice. |
| Processing is idempotent | Each step attempt has a unique key, so a repeat has no second effect inside FlowForge. |
| State survives crashes | The claim is committed before the task is acknowledged. After that its lease protects the step. |
| Business rules stay independent | The engine's rules can be tested without a database, Redis or HTTP. |

Exactly-once effects on external services can't be guaranteed: a worker can crash after calling a
service and before recording it. Integrations should send an idempotency key where the service
supports one.
