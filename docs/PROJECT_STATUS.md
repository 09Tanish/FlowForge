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
- Workflows: create, change, validate, publish and archive through the [API](api/workflows.md). Published
  versions can't change.
- Runs: create once per key, list and inspect through the [API](api/runs.md). **They stay pending.**
- Storage for the state, attempts, outputs and events of runs. Only tests use the part that records progress.
- Workflow rules as a library: format, node contracts, validation, state machines and planning.
- Data: PostgreSQL with seven tables, a Redis connection, and Alembic migrations.
- Web: responsive shell with four sections, live API and system status, light and dark themes.
- Delivery: Docker Compose stack, six test suites, GitHub Actions.

## Doesn't exist yet

- Executing a run: the engine, the orchestrator, workers and the scheduler.
- An interface for workflows and runs. Any use of Redis beyond a connection check.
- Sign-in and access control.
- Metrics, dashboards and deployment.

## Phase 1

| Part | Contents | State |
| --- | --- | --- |
| 1A Groundwork | Shared Python workspace, migration lock (F-09), safe logging of background errors (F-15) | Merged in [PR 4](https://github.com/09Tanish/FlowForge/pull/4) |
| 1B Core rules | Workflow format, node contracts, validation, state machines, planning. No database. | Merged in [PR 6](https://github.com/09Tanish/FlowForge/pull/6) |
| 1C.1 Persistence and API | Tables, migration, workflow and run API, storage of run state | In review |
| 1C.2 Execution engine | Engine process, leases, recovery, crash and restart tests, read-only view | Not started. Needs the owner's approval. |

### Phase 1B completion

- Merged on 2026-12-22 as `4f2e14b`, from `5ba65cd`. All five CI jobs passed
  [before](https://github.com/09Tanish/FlowForge/actions/runs/51177814534) and
  [after](https://github.com/09Tanish/FlowForge/actions/runs/51178175799) the merge.
- PR 5 was closed by GitHub at the same time, because PR 6 contained its commit. It was never merged separately.
- The owner accepted decision 0006, with the clarification that a step has one accepted outcome but can take
  several attempts.
- 349 tests: 308 without services, 15 integration, 17 frontend, 9 end-to-end. Coverage of the core was 99.9 %.

The architecture is recorded in [decisions](decisions/README.md) 0002 to 0007. 0007 is proposed with Phase 1C.1.

## Open findings

8 findings are open: F-07, F-08, F-10 to F-12, F-14, F-16 and F-17. F-17 has a deadline: before Redis
carries work. See [technical debt](TECHNICAL_DEBT.md).
