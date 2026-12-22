# Project status

**Phase 0 is implemented and waiting for review.** Phase 1 has not started and needs approval.

## Works today

- API: validated configuration, health and readiness endpoints, JSON logs, request IDs, one error shape,
  CORS, OpenAPI, graceful shutdown.
- Data: PostgreSQL and Redis connections, and Alembic with an empty baseline.
- Web: responsive shell with four sections, live API and system status, light and dark themes.
- Delivery: Docker Compose stack, four test suites, GitHub Actions.

## Doesn't exist yet

- Workflows, runs, the engine, the orchestrator, workers and the scheduler.
- Any application table, and any use of Redis beyond a connection check.
- Sign-in and access control.
- Metrics, dashboards and deployment.
