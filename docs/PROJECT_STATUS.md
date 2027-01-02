# Project status

**Phases 0 and 1 are accepted. Phase 2 is in progress**: milestones 2A, reliable delivery through Redis, and 2B, distributed workers, are
accepted. So is [2C as a whole](acceptance/phase-2c-acceptance.md), retries and failed runs: 2C.1, the rules, 2C.2, their execution, 2C.3, the list of failures with reviews, and 2C.4,
recovery runs. 2C.5, fairness after an outage, is accepted too. **Retries and recovery runs are switched off.** Only the owner decides when that changes.
**[2D as a whole](acceptance/phase-2d-acceptance.md)**, observability and reliability, was accepted on 2026-12-29 with documented limitations. Metrics are switched off by default.
**Everything up to Phase 5 is being implemented locally**, as the owner asked on 2026-12-28. The state of each part is in the [progress](MASTER_PROGRESS.md).

| Phase | State | Evidence |
| --- | --- | --- |
| 0 | Accepted on 2026-12-22, `main` at `e78d2cd` | [Acceptance record](acceptance/phase-0-acceptance.md) |
| 1 | Accepted with the merge of [PR 8](https://github.com/09Tanish/FlowForge/pull/8) | [Acceptance record](acceptance/phase-1-acceptance.md), [final audit](reviews/phase-1-final-audit.md) |
| 2 | Accepted: milestones 2A to 2E | [Below](#phase-2), [roadmap](ROADMAP.md#phase-2) |
| 3 to 5 | Accepted | [Record](acceptance/phases-2e-to-5-acceptance.md), [progress](MASTER_PROGRESS.md) |

## Works today

- API: validated configuration, health and readiness endpoints, JSON logs, request IDs, one error shape,
  CORS, OpenAPI, bounded shutdown.
- Workflows: create, change, validate, publish and archive through the [API](api/workflows.md). Published
  versions can't change.
- Runs: create once per key, list, inspect and cancel through the [API](api/runs.md).
- **Execution:** the [engine](architecture/execution-engine.md) executes six built-in node types with conditions,
  parallel paths and merges, and continues after a crash. See the
  [demonstrations](demonstrations/phase-1c.md).
- **Delivery:** ready steps reach the workers through a [Redis stream](architecture/redis-delivery.md). Redis may repeat, delay or lose
  everything. See the [demonstrations](demonstrations/phase-2a.md).
- **Several processes:** [any number of workers](architecture/distributed-workers.md) and one active orchestrator. Each of them may be stopped, killed,
  frozen or cut off. See the [demonstrations](demonstrations/phase-2b.md).
- **Failed runs:** a list with filters, every attempt of a step, and [reviews](api/failures.md#reviews) that say what people did about it. See the
  [demonstration](demonstrations/phase-2c3.md).
- **Operations:** the state of the workers and of the queue at this moment, through the [API](api/operations.md).
- Workflow rules as a library: format, node contracts, validation, state machines and planning.
- Data: PostgreSQL with nine tables, and Alembic migrations.
- Web: workflows, executions with steps, data, errors and timeline, failures, live system status, light and dark
  themes. Reviews are the only thing that can be changed there, while the switch is closed.
- Development: Docker Compose stack, automated tests of every part, GitHub Actions.

## Built, but switched off

- **[Metrics](architecture/metrics.md)**: 72 of them for Prometheus, on a port of their own. A [second Compose file](development/monitoring.md) switches them on.
- **Automatic retries of failed steps, and deadlines for runs**, for workflows in format 2. See the [demonstrations](demonstrations/phase-2c2.md). They stay off
  [until the owner opens the switch](architecture/phase-2c-readiness.md#the-switch), which needs [evidence for the backup](architecture/backup-restoration.md#before-api_retries_enabled-may-be-opened) first. No built-in node has temporary failures, so they become
  useful with the connectors of Phase 4.
- **[Recovery runs](architecture/linked-recovery.md)**, which continue a failed or cancelled run without repeating what succeeded. See the [demonstrations](demonstrations/phase-2c4.md). The
  interface shows what would happen, and says that it is switched off.

## Built since then, accepted on 2026-12-30

| Part | Where |
| --- | --- |
| Timeline of each run, structured events in the log | [Slow runs](development/slow-runs.md) |
| Dashboards and alert rules | [Monitoring](development/monitoring.md) |
| Backup with restoration and comparison | [Backup](architecture/backup-restoration.md) |
| Schedules | [Scheduling](architecture/scheduling.md), [decision 0014](decisions/0014-scheduling.md) |
| Visual editor, versions, starting and watching runs | [Builder](development/builder.md) |
| HTTP and data nodes, credentials, webhooks | [Connectors](architecture/connectors.md), [decision 0016](decisions/0016-connectors.md) |
| Sign-in, roles, users, audit log, limits | [Security](architecture/security.md), [decision 0017](decisions/0017-sign-in-and-roles.md) |
| Deleting old data, removing the data of a run | [Deleting old data](architecture/retention.md), [decision 0018](decisions/0018-retention.md) |
| Files for one server with HTTPS | [Deployment](development/deployment.md) |
| Files for Render, never deployed | [Render](development/render.md) |

## Doesn't exist

- Nodes that execute code, and connectors for single products.
- Rights for single workflows, teams, a second factor.
- A deployment. The files were only tried locally.

## Phase 2

| Milestone | Contents | State |
| --- | --- | --- |
| 2A Reliable delivery | F-17 corrected, message contract, dispatcher with reconciliation, consumer group, claim by message, recovery from every loss in Redis | Accepted, [PR 9](https://github.com/09Tanish/FlowForge/pull/9) |
| 2B Distributed workers | Slow engines corrected, orchestrator and workers as separate processes, one active orchestrator, registry and heartbeats, limits, graceful shutdown, operations API | Accepted, [PR 10](https://github.com/09Tanish/FlowForge/pull/10) |
| 2C Retries and failed runs | Retry policies, waiting steps, list of failures, recovery runs, workflow format 2 | Architecture accepted: [decision 0011](decisions/0011-retries-and-terminal-failures.md). 2C.1 accepted, [PR 13](https://github.com/09Tanish/FlowForge/pull/13). 2C.2 accepted, [PR 14](https://github.com/09Tanish/FlowForge/pull/14). 2C.3 accepted, [PR 15](https://github.com/09Tanish/FlowForge/pull/15). 2C.4 accepted, [PR 16](https://github.com/09Tanish/FlowForge/pull/16). [2C as a whole](acceptance/phase-2c-acceptance.md) accepted, switched off. 2C.5 accepted, [PR 17](https://github.com/09Tanish/FlowForge/pull/17). |
| 2D Observability and reliability | Metrics, timeline of a run, bottlenecks, limits, long tests, backup | **Architecture accepted**: [decision 0013](decisions/0013-observability-and-reliability.md), [PR 18](https://github.com/09Tanish/FlowForge/pull/18). 2D.1 accepted on 2026-12-28. [2D as a whole](acceptance/phase-2d-acceptance.md) accepted on 2026-12-29, with documented limitations. [PR 19](https://github.com/09Tanish/FlowForge/pull/19). |
| 2E | See the [roadmap](ROADMAP.md#phase-2) | [Accepted](acceptance/phases-2e-to-5-acceptance.md) on 2026-12-30, [PR 19](https://github.com/09Tanish/FlowForge/pull/19) |

### Milestone 2D.1, metrics

- **Accepted on 2026-12-28**, with its [documented limitations](reviews/phase-2d1-acceptance-report.md). Not pushed: the quota of GitHub Actions was used up, so every job of the CI ran locally.
- [How it works](architecture/metrics.md), [catalogue](architecture/metrics-catalogue.md), [guide](development/monitoring.md), [test of each metric](reviews/phase-2d1-metric-tests.md),
  [verification](reviews/phase-2d1-verification.md), [benchmark](benchmarks/phase-2d1.md).
- No migration, no change of the API, of the messages in Redis or of the rules of execution. New: `prometheus-client`, `METRICS_PORT`, `METRICS_HOST`, `docker-compose.monitoring.yml`, and a limit for the logs of containers.

### Milestone 2D, architecture

- **Accepted on 2026-12-27**, with the recommendations O-1 to O-12. Only documents: no code, migration, dependency, setting or CI job changed.
- [Assessment, bottlenecks, targets, milestones and decisions](architecture/phase-2d-readiness.md), with new [measurements](benchmarks/phase-2d-baseline.md) from a throwaway copy.
- Details: [metrics](architecture/metrics-catalogue.md), [tracing and logs](architecture/distributed-tracing.md), [capacity](architecture/capacity-planning.md), [dashboards](architecture/operational-dashboards.md),
  [reliability tests](architecture/reliability-testing.md), [backup](architecture/backup-restoration.md).
- **Not run:** all tests over a long time, and everything on more than one machine.

### Milestone 2C.5, fairness after an outage

- **Accepted on 2026-12-26**, like [decision 0012](decisions/0012-fairness-after-an-outage.md). [PR 17](https://github.com/09Tanish/FlowForge/pull/17). [Verification](reviews/phase-2c5-verification.md), [benchmark](benchmarks/phase-2c5.md).
- If very many retries become due at once, new runs hardly notice it: a small one takes at most a second beside 10,000, instead of up to 68. Both kinds share the places and take turns.
- No migration, no setting, no change of the API. While retries are switched off, the engine behaves as before.
- **1,591 tests** instead of 1,568. 42 protections were broken on purpose, and all are noticed.

### Milestone 2C.4, recovery runs

- **Accepted on 2026-12-26**, together with 2C as a whole. [PR 16](https://github.com/09Tanish/FlowForge/pull/16). [Verification](reviews/phase-2c4-verification.md), [demonstrations](demonstrations/phase-2c4.md), [benchmark](benchmarks/phase-2c4.md), and the [acceptance of 2C as a
  whole](acceptance/phase-2c-acceptance.md).
- A failed or cancelled run is continued by a new one, once. What succeeded is reused, skipped paths stay skipped, the rest is executed. If a step may already have had an effect, a person has to confirm
  exactly this step. The old run never changes.
- **It is switched off** with the same switch as retries. An older worker also keeps it from being used, and PostgreSQL refuses older engines.
- Migration `0007`. Undoing it is refused as soon as there is a recovery run.
- **1,568 tests** instead of 1,468, all pass. 93 protections were broken on purpose: 92 are noticed, 1 can't change any result.
- **For the owner to decide:** when the switch is opened. [Decision 0012](decisions/0012-fairness-after-an-outage.md) was accepted on 2026-12-26.

### Milestone 2C.3, list of failures

- **Accepted on 2026-12-25.** Merged as `a94df09`. All eight CI jobs passed [before](https://github.com/09Tanish/FlowForge/actions/runs/51846852643) and
  [after](https://github.com/09Tanish/FlowForge/actions/runs/51848610496) the merge. [PR 15](https://github.com/09Tanish/FlowForge/pull/15). [Verification](reviews/phase-2c3-verification.md), [demonstration](demonstrations/phase-2c3.md), [benchmark](benchmarks/phase-2c3.md).
- The page **Failures** lists every failed run, with filters for the review, the reason, the code and the workflow. Each has a page with its failed steps, all attempts, and a review with a
  note. [API](api/failures.md).
- It works for everybody, also for runs that failed before, and doesn't need the switch. A review never changes a run.
- Migration `0006`: a table for reviews, three indexes and statistics. No existing table got a column. Undoing it is refused as soon as there are reviews.
- The first page takes 10 ms with 100,000 failed runs. The goal was 50.
- 1,468 tests: 848 without services, 537 integration, 61 frontend, 22 end-to-end. Before: 1,406, which all still exist. 101 protections were broken on purpose: a test fails for 99, and two
  can't change any result.

### Milestone 2C.2, execution of retries

- **Accepted on 2026-12-25.** Merged as `971d3c9`, from `5f780b9`. All eight CI jobs passed [before](https://github.com/09Tanish/FlowForge/actions/runs/51775852257) and
  [after](https://github.com/09Tanish/FlowForge/actions/runs/51804162784) the merge. [Verification](reviews/phase-2c2-verification.md),
  [demonstrations](demonstrations/phase-2c2.md), [benchmark](benchmarks/phase-2c2.md). [PR 14](https://github.com/09Tanish/FlowForge/pull/14).
- A failed step waits and is tried again, if the policy of its node allows it. A run can have a deadline. Waiting survives crashes, restarts and the loss of everything in
  Redis, because its time is in PostgreSQL. One attempt is never counted twice.
- **It is switched off.** `API_RETRIES_ENABLED` is `false`, and the API refuses format 2 as before. An older worker also keeps format 2 from being used.
- Migration `0005`. Undoing it is refused as soon as something of format 2 exists.
- API and web interface show waiting steps with the time of the next attempt, and why a step gave up.
- 1,406 tests: 848 without services, 498 integration, 42 frontend, 18 end-to-end. Before: 1,261, which all still exist. 82 protections were broken on purpose: a test fails for 79, and three
  can't change anything.
- Without retries it is as fast as before. With 10,000 runs that become due at the same moment, nothing was lost or done twice, and no transaction took longer than 73 ms.
- **For the owner to decide**, not urgent while the switch is closed: after such an outage, [new runs wait for all due
  retries](reviews/phase-2c2-verification.md#for-the-owner-to-decide).

### Milestone 2C.1, rules for retries

- **Accepted on 2026-12-25.** Merged as `513a948`, from `140f146`. All eight CI jobs passed
  [before](https://github.com/09Tanish/FlowForge/actions/runs/51743555247) and [after](https://github.com/09Tanish/FlowForge/actions/runs/51745614745) the
  merge. [PR 13](https://github.com/09Tanish/FlowForge/pull/13), [verification](reviews/phase-2c1-verification.md),
  [benchmark](benchmarks/phase-2c1.md).
- In the core: [format 2](architecture/workflow-definition.md#format-2), [kinds of failures](architecture/failure-classification.md), [retry
  policy](architecture/retry-policy.md), the states `waiting` and `reused` with [counters and deadlines](architecture/retry-state-machine.md), and the
  rules of [recovery runs](architecture/dead-letter-management.md#recovery-runs).
- Whether a node may be repeated is part of its [contract](architecture/node-contracts.md#repeatable) now, not of its handler. The engine asks the core
  what follows a lost attempt. It behaves as before.
- It changed nothing for users: the API refused format 2, no table changed, and no failed step was tried again.
- 1,261 tests: 847 without services, 358 integration, 39 frontend, 17 end-to-end. Before: 878, which all still exist.
- 1,513,896 answers of the old and the new core were the same for format 1. In 100,012 random runs with retries, crashes, deadlines and recoveries, no rule was
  broken. 58 protections were broken on purpose, and a test fails for each.
- **Slower:** planning a workflow takes 20 to 40 % longer, which is up to half a millisecond with 100 nodes, once for each run in each process.

### Milestone 2C, architecture

- The owner accepted decision 0011 with all twelve recommendations on 2026-12-25, with five
  [clarifications](decisions/0011-retries-and-terminal-failures.md#clarifications-of-the-owner). The correction of F-24 comes first: see below. 2C.1
  needs an approval of its own.
- Merged on 2026-12-25 as `f4d3856`, from `ff4f9da`. All eight CI jobs passed [before](https://github.com/09Tanish/FlowForge/actions/runs/51698448092)
  and [after](https://github.com/09Tanish/FlowForge/actions/runs/51699494917) the merge.
- Only documents: [decision 0011](decisions/0011-retries-and-terminal-failures.md) with twelve questions and their answers, [states and counters](architecture/retry-state-machine.md),
  [policy and failures](architecture/retry-policy.md), [scheduling and storage](architecture/retry-scheduling.md), [failed runs and recovery](architecture/dead-letter-management.md),
  [compatibility, tests and plan](architecture/phase-2c-readiness.md). No application code, no migration and no test was changed.
- The design was tried with a [throwaway prototype](architecture/phase-2c-readiness.md#evidence) outside the repository. That proves nothing about code that doesn't exist yet.
- One finding about the accepted code of 2B came out of it, F-24.

### F-24, corrected before milestone 2C.1

- In a run that several workers use without a pause, the orchestrator noticed a lost attempt very late. Now it queues for the run like the workers do.
  With 1 to 8 workers on one run, the longest delay after the end of the lease was 45 to 56 s before, and is 0.6 to 0.8 s now.
- [Review](reviews/f24-lock-starvation.md) with the reason, the alternatives and what remains. [Benchmark](benchmarks/f24-recovery.md) before and
  after.
- 878 tests: 464 without services, 358 integration (33 of them new), 39 frontend, 17 end-to-end. Before: 845, which all still exist. All new ones fail
  without the correction. 11 protections were broken on purpose, and a test fails for each.
- No migration, no new setting, no change of the API or of the workflow format. The orchestrator uses 4 connections instead of 3.
- Nothing of 2C was built with it.
- Merged on 2026-12-25 as `b97ec50`, from `0e8ffc9`. All eight CI jobs passed [before](https://github.com/09Tanish/FlowForge/actions/runs/51730540109)
  and [after](https://github.com/09Tanish/FlowForge/actions/runs/51736246504) the merge.
- The owner accepted the correction on 2026-12-25, and with it that the target of two seconds [isn't met beside a run that somebody keeps
  locked](benchmarks/f24-recovery.md#beside-a-run-that-stays-locked). A weakness that was found on the way stays open: a worker that waits for such a run delays the other
  steps that it has received, by up to 8.5 seconds. It is recorded in the [technical debt](TECHNICAL_DEBT.md#planned-improvements).

### Milestone 2B

- The owner accepted the milestone on 2026-12-24, with [decision 0010](decisions/0010-distributed-workers.md), which says how it is built.
- Merged on 2026-12-24 as `b0cdf9b`, from `9b815db`. All eight CI jobs passed [before](https://github.com/09Tanish/FlowForge/actions/runs/51639428829) and
  [after](https://github.com/09Tanish/FlowForge/actions/runs/51642040463) the merge.
- **The regression of 2A is corrected.** One run with 1,000 parallel steps reached 66, 42, 32 and 30 steps per second with 1, 2, 4 and 8 engines. Now it reaches
  118, 122, 112 and 104. Each engine had loaded all steps again under the lock on the run, and all engines had sent the same steps.
- **Changed behaviour**, all in 0010: the service `engine` became `orchestrator` and `worker`. A step of an unknown type waits if a worker of the last day
  knew it. A lost attempt of an unknown type fails with `outcome_unknown` instead of being repeated.
- Migration `0004`: the table `workers`, the column `steps.ready_at` and one index.
- 845 tests: 464 without services, 325 integration (94 of them new), 39 frontend, 17 end-to-end. Before: 740, which all still exist.
- One defect was found and corrected that existed since Phase 1: [F-23](TECHNICAL_DEBT.md#corrected-in-milestone-2b).
- 77 protections were broken on purpose, 48 of them new ones. 75 breakages make a test fail, and two change nothing because of a second protection.
  Seven weren't noticed at first, so the tests were extended.
- The 107 tests of leadership, claiming, recovery, stopping and delivery ran three times on an overloaded machine: 320 of 321 passed. In the other one,
  the test had expected something for longer than its lease lasted. It was corrected and passed three more times.
- [Failure matrix](architecture/distributed-recovery.md#failure-matrix), [demonstrations](demonstrations/phase-2b.md), [benchmark](benchmarks/phase-2b.md).

### Milestone 2A

- The owner accepted the principles P2-1 to P2-9 on 2026-12-23: [decision 0009](decisions/0009-redis-delivery.md).
- The owner accepted the milestone on 2026-12-23, including that runs wait while Redis is away.
- **Changed behaviour:** without Redis runs wait. In Phase 1 they continued. One integration test described the old behaviour and was
  replaced by a stricter one.
- No migration was needed. `dispatched_at` and its index exist since `0002`.
- 740 tests: 453 without services, 231 integration (48 of them for the delivery), 39 frontend, 17 end-to-end. Before: 657.
- 29 protections were broken on purpose. 27 breakages make a test fail, and two change nothing because of a second protection.
- Several engines on one large run were slower than one. Corrected in 2B.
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

3 findings are open: F-14, F-16 (only what the base images bring) and F-25. F-17 was corrected in milestone 2A, and F-24 before 2C.1. See [technical debt](TECHNICAL_DEBT.md).
