# Project status

**Phase 0 is accepted. Phase 1 is in progress.** The owner approved its start on 2026-12-22.

| Phase | State | Evidence |
| --- | --- | --- |
| 0 | Accepted on 2026-12-22, `main` at `e78d2cd` | [Acceptance record](acceptance/phase-0-acceptance.md) |
| 1 | In progress | Pull requests below |
| 2 to 5 | Not started | [Roadmap](ROADMAP.md) |

## Works today

- API: validated configuration, health and readiness endpoints, JSON logs, request IDs, one error shape,
  CORS, OpenAPI, bounded shutdown.
- Data: PostgreSQL and Redis connections, and Alembic with an empty baseline.
- Workflow rules as a library: format, node contracts, validation, state machines and planning. Nothing uses
  them yet, and no node can be executed.
- Web: responsive shell with four sections, live API and system status, light and dark themes.
- Delivery: Docker Compose stack, six test suites, GitHub Actions.

## Doesn't exist yet

- Saved workflows, runs, the engine, the orchestrator, workers and the scheduler.
- Any application table, and any use of Redis beyond a connection check.
- Sign-in and access control.
- Metrics, dashboards and deployment.

## Phase 1

| Part | Contents | State |
| --- | --- | --- |
| 1A Groundwork | Shared Python workspace, migration lock (F-09), safe logging of background errors (F-15) | Merged in [PR 4](https://github.com/09Tanish/FlowForge/pull/4) |
| 1B Core rules | Workflow format, node contracts, validation, state machines, planning. No database. | In review |
| 1C Engine | Tables, API, engine process, crash and restart tests, read-only view | Not started |

The architecture is recorded in [decisions](decisions/README.md) 0002 to 0005. 0006, the workflow format and step
rules, is proposed with 1B.

## Open findings

8 findings are open: F-07, F-08, F-10 to F-12, F-14, F-16 and F-17. F-17 has a deadline: before Redis
carries work. See [technical debt](TECHNICAL_DEBT.md).
