# Project status

**Phase 0 is accepted and merged.** Phase 1 has not started. It needs four architecture decisions and the
owner's explicit approval.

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

The owner decides:

1. Whether Phase 1 already uses Redis Streams.
2. How a saved step reaches Redis reliably.
3. Where code shared by several services lives.
4. Which processes Phase 1 runs.

Each decision then becomes a record in [decisions](decisions/README.md).

## Open findings

11 findings are open: F-07 to F-17. None blocks Phase 0. Three have a fixed deadline: F-09 before the first
table, F-15 before the first background task, and F-17 before Redis carries work. See
[technical debt](TECHNICAL_DEBT.md).
