# Project status

**Phases 0 and 1 are accepted. Phase 2 has begun**: milestone 2A, reliable delivery through Redis, is accepted. The other milestones
need the owner's approval first.

| Phase | State | Evidence |
| --- | --- | --- |
| 0 | Accepted on 2026-12-22, `main` at `e78d2cd` | [Acceptance record](acceptance/phase-0-acceptance.md) |
| 1 | Accepted with the merge of [PR 8](https://github.com/09Tanish/FlowForge/pull/8) | [Acceptance record](acceptance/phase-1-acceptance.md), [final audit](reviews/phase-1-final-audit.md) |
| 2 | Milestone 2A accepted. 2B to 2E not started. | [Below](#phase-2), [roadmap](ROADMAP.md#phase-2) |
| 3 to 5 | Not started | [Roadmap](ROADMAP.md) |

## Works today

- API: validated configuration, health and readiness endpoints, JSON logs, request IDs, one error shape,
  CORS, OpenAPI, bounded shutdown.
- Workflows: create, change, validate, publish and archive through the [API](api/workflows.md). Published
  versions can't change.
- Runs: create once per key, list, inspect and cancel through the [API](api/runs.md).
- **Execution:** the [engine](architecture/execution-engine.md) executes six built-in node types with conditions,
  parallel paths and merges, and continues after a crash. See the
  [demonstrations](demonstrations/phase-1c.md).
- **Delivery:** ready steps reach the worker through a [Redis stream](architecture/redis-delivery.md). Redis may repeat, delay or lose
  everything. See the [demonstrations](demonstrations/phase-2a.md).
- Workflow rules as a library: format, node contracts, validation, state machines and planning.
- Data: PostgreSQL with seven tables, and Alembic migrations.
- Web, read only: workflows, executions with steps, data, errors and timeline, live system status, light and dark
  themes.
- Operation: Docker Compose stack, eight test suites, GitHub Actions.

## Doesn't exist yet

- Several engines or workers, retries of failed steps, and the scheduler.
- An editor. Creating, starting and cancelling happen through the API.
- Nodes that reach other services or execute code.
- Sign-in and access control.
- Metrics, dashboards and deployment.

## Phase 2

| Milestone | Contents | State |
| --- | --- | --- |
| 2A Reliable delivery | F-17 corrected, message contract, dispatcher with reconciliation, consumer group, claim by message, recovery from every loss in Redis | Accepted, [PR 9](https://github.com/09Tanish/FlowForge/pull/9) |
| 2B to 2E | See the [roadmap](ROADMAP.md#phase-2) | Not started |

### Milestone 2A

- The owner accepted the principles P2-1 to P2-9 on 2026-12-23: [decision 0009](decisions/0009-redis-delivery.md).
- The owner accepted the milestone on 2026-12-23, including that runs wait while Redis is away.
- **Changed behaviour:** without Redis runs wait. In Phase 1 they continued. One integration test described the old behaviour and was
  replaced by a stricter one.
- No migration was needed. `dispatched_at` and its index exist since `0002`.
- 740 tests: 453 without services, 231 integration (48 of them for the delivery), 39 frontend, 17 end-to-end. Before: 657.
- 29 protections were broken on purpose. 27 breakages make a test fail, and two change nothing because of a second protection.
- **Open for 2B:** several engines on one large run are slower than one.
- [Failure matrix](architecture/delivery-failure-matrix.md), [benchmark](benchmarks/phase-2a.md).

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

The architecture is recorded in [decisions](decisions/README.md) 0002 to 0008.

## Open findings

5 findings are open: F-10 to F-12, F-14 and F-16. F-17 was corrected in milestone 2A. See
[technical debt](TECHNICAL_DEBT.md).
