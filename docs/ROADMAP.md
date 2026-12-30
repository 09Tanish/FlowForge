# Roadmap

A phase starts only after the owner approves it. On 2026-12-28 the owner authorized the local implementation of everything up to Phase 5 in one go. **Each part still needs their acceptance**: see the [progress](MASTER_PROGRESS.md).

| Phase | Scope | State |
| --- | --- | --- |
| 0 | Architecture and infrastructure foundation | Accepted |
| 1 | Core workflow execution engine | Accepted |
| 2 | Distributed execution and reliability | 2A to 2D accepted, 2E built, see below |
| 3 | Visual workflow builder | Built, not accepted |
| 4 | Integrations and advanced automation | Built, not accepted |
| 5 | Monitoring, security, scaling and production readiness | Built, not accepted. Nothing is deployed. |

## Phase 2

The owner approved the [architecture](decisions/0009-redis-delivery.md) on 2026-12-23. Each milestone has its own pull request and report, and starts
only after the owner accepted the one before it and approved the next.

| Milestone | Contents | State |
| --- | --- | --- |
| 2A | Reliable delivery of steps through Redis. Still one engine process. | Accepted, merged on 2026-12-24 |
| 2B | [Distributed workers](architecture/distributed-workers.md) and one active orchestrator | Accepted, merged on 2026-12-24 |
| 2C | Retry policies and management of failed steps | [Architecture accepted](decisions/0011-retries-and-terminal-failures.md) on 2026-12-25. [Accepted as a whole](acceptance/phase-2c-acceptance.md) on 2026-12-26, switched off: 2C.1, the rules in the core, 2C.2, their execution, 2C.3, the [list of failures](reviews/phase-2c3-verification.md), and 2C.4, [recovery runs](reviews/phase-2c4-verification.md). 2C.5, [fairness after an outage](decisions/0012-fairness-after-an-outage.md), is [built](reviews/phase-2c5-verification.md) and accepted on 2026-12-26. |
| 2D | Observability, performance and reliability | [Architecture accepted](decisions/0013-observability-and-reliability.md) on 2026-12-27. 2D.1, [metrics](architecture/metrics.md), was accepted on 2026-12-28 with its [documented limitations](reviews/phase-2d1-acceptance-report.md). [2D as a whole](acceptance/phase-2d-acceptance.md) was accepted on 2026-12-29, with documented limitations. |
| 2E | Scheduling of workflows | Built, not accepted |

2C is built in [four parts](architecture/phase-2c-readiness.md#milestones), 2C.1 to 2C.4, each with its own approval.
[F-24](reviews/f24-lock-starvation.md) had to be corrected before them. The owner accepted the correction on 2026-12-25.

2D is built in [five parts](architecture/phase-2d-readiness.md#milestones), each with its own approval: 2D.1 metrics, 2D.2 timeline of a run and logs, 2D.3 bottlenecks, 2D.4 limits and failures, 2D.5 endurance, backup and
acceptance. Scheduling stays in 2E.

Planned technologies, by phase: React Flow in 3, and JWT sign-in, roles and Grafana in 5.
WebSockets arrive with the first feature that needs live updates.
