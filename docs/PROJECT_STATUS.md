# Project status

**Phase 0 is accepted and merged.** Phase 1 has not started. Its architecture is decided, and it
needs the owner's approval to start.

| Phase | State | Evidence |
| --- | --- | --- |
| 0 | Accepted on 2026-12-22, `main` at `e78d2cd` | [Acceptance record](acceptance/phase-0-acceptance.md) |
| 1 to 5 | Not started | [Roadmap](ROADMAP.md) |

## Works today

- API: validated configuration, health and readiness endpoints, JSON logs, request IDs, one error shape,
  CORS, OpenAPI, bounded shutdown.
- Data: PostgreSQL and Redis connections, and Alembic with an empty baseline.
- Web: responsive shell with four sections, live API and system status, light and dark themes.
- Delivery: Docker Compose stack, four test suites with 68 tests, GitHub Actions.

## Doesn't exist yet

- Workflows, runs, the engine, the orchestrator, workers and the scheduler.
- Any application table, and any use of Redis beyond a connection check.
- Sign-in and access control.
- Metrics, dashboards and deployment.

## Before Phase 1

The owner decided four questions on 2026-12-22:

1. [PostgreSQL hands out work in Phase 1](decisions/0002-postgres-hands-out-work-in-phase-1.md), Redis
   Streams from Phase 2.
2. [The step's own row records whether it was sent](decisions/0003-step-row-records-dispatch.md).
3. [One Python workspace](decisions/0004-python-workspace.md) holds the shared code and a pure core.
4. [One engine process](decisions/0005-one-engine-process-in-phase-1.md) runs beside the API.

Still needed: the owner's approval to start Phase 1.

## Open findings

11 findings are open: F-07 to F-17. None blocks Phase 0. Three have a fixed deadline: F-09 before the first
table, F-15 before the first background task, and F-17 before Redis carries work. See
[technical debt](TECHNICAL_DEBT.md).
