# Project status

**Phases 0 and 1 are accepted. Phase 2 hasn't started** and needs the owner's approval first.

| Phase | State | Evidence |
| --- | --- | --- |
| 0 | Accepted on 2026-12-22, `main` at `e78d2cd` | [Acceptance record](acceptance/phase-0-acceptance.md) |
| 1 | Accepted with the merge of [PR 8](https://github.com/09Tanish/FlowForge/pull/8) | [Acceptance record](acceptance/phase-1-acceptance.md), [final audit](reviews/phase-1-final-audit.md) |
| 2 to 5 | Not started | [Roadmap](ROADMAP.md) |

## Works today

- API: validated configuration, health and readiness endpoints, JSON logs, request IDs, one error shape,
  CORS, OpenAPI, bounded shutdown.
- Workflows: create, change, validate, publish and archive through the [API](api/workflows.md). Published
  versions can't change.
- Runs: create once per key, list, inspect and cancel through the [API](api/runs.md).
- **Execution:** the [engine](architecture/execution-engine.md) executes six built-in node types with conditions,
  parallel paths and merges, and continues after a crash. See the
  [demonstrations](demonstrations/phase-1c.md).
- Workflow rules as a library: format, node contracts, validation, state machines and planning.
- Data: PostgreSQL with seven tables, a Redis connection, and Alembic migrations.
- Web, read only: workflows, executions with steps, data, errors and timeline, live system status, light and dark
  themes.
- Delivery: Docker Compose stack, seven test suites, GitHub Actions.

## Doesn't exist yet

- Several engines or workers, retries of failed steps, and the scheduler. Any use of Redis beyond a connection check.
- An editor. Creating, starting and cancelling happen through the API.
- Nodes that reach other services or execute code.
- Sign-in and access control.
- Metrics, dashboards and deployment.

## Phase 1

| Part | Contents | State |
| --- | --- | --- |
| 1A Groundwork | Shared Python workspace, migration lock (F-09), safe logging of background errors (F-15) | Merged in [PR 4](https://github.com/09Tanish/FlowForge/pull/4) |
| 1B Core rules | Workflow format, node contracts, validation, state machines, planning. No database. | Merged in [PR 6](https://github.com/09Tanish/FlowForge/pull/6) |
| 1C.1 Persistence and API | Tables, migration, workflow and run API, storage of run state | Merged in [PR 7](https://github.com/09Tanish/FlowForge/pull/7) |
| 1C.2 Execution engine | Engine process, leases, recovery, crash and restart tests, read-only view, final audit | Merged in [PR 8](https://github.com/09Tanish/FlowForge/pull/8) |

### Phase 1C.2 completion

- The owner accepted decision 0008 on 2026-12-23, and allowed the merge under conditions that the
  [acceptance record](acceptance/phase-1-acceptance.md#conditions-of-the-merge) lists.
- The final audit found five defects. All are corrected.
- 657 tests: 418 without services, 183 integration, 39 frontend, 17 end-to-end.

### Phase 1C.1 completion

- Merged on 2026-12-22 as `cc3a2fc`, from `f61281a`. All five CI jobs passed
  [before](https://github.com/09Tanish/FlowForge/actions/runs/51183344793) and
  [after](https://github.com/09Tanish/FlowForge/actions/runs/51186315300) the merge.
- The owner accepted decision 0007, with the condition that a policy for retention, sensitive data and credentials is
  approved before several people use FlowForge.

### Phase 1B completion

- Merged on 2026-12-22 as `4f2e14b`, from `5ba65cd`. All five CI jobs passed
  [before](https://github.com/09Tanish/FlowForge/actions/runs/51177814534) and
  [after](https://github.com/09Tanish/FlowForge/actions/runs/51178175799) the merge.
- PR 5 was closed by GitHub at the same time, because PR 6 contained its commit. It was never merged separately.
- The owner accepted decision 0006, with the clarification that a step has one accepted outcome but can take
  several attempts.
- 349 tests: 308 without services, 15 integration, 17 frontend, 9 end-to-end. Coverage of the core was 99.9 %.

The architecture is recorded in [decisions](decisions/README.md) 0002 to 0008. The proposals for Phase 2 are in
[Phase 2 readiness](architecture/phase-2-readiness.md). None of them is decided.

## Open findings

6 findings are open: F-10 to F-12, F-14, F-16 and F-17. F-17 has a deadline: before Redis
carries work, so before Phase 2. See [technical debt](TECHNICAL_DEBT.md).
