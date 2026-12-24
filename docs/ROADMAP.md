# Roadmap

A phase starts only after the owner approves it.

| Phase | Scope | State |
| --- | --- | --- |
| 0 | Architecture and infrastructure foundation | Accepted |
| 1 | Core workflow execution engine | Accepted |
| 2 | Distributed execution and reliability | 2A accepted, 2B waits for its review, see below |
| 3 | Visual workflow builder | Not started |
| 4 | Integrations and advanced automation | Not started |
| 5 | Monitoring, security, scaling and production readiness | Not started |

## Phase 2

The owner approved the [architecture](decisions/0009-redis-delivery.md) on 2026-12-23. Each milestone has its own pull request and report, and starts
only after the owner accepted the one before it and approved the next.

| Milestone | Contents | State |
| --- | --- | --- |
| 2A | Reliable delivery of steps through Redis. Still one engine process. | Accepted, merged on 2026-12-24 |
| 2B | [Distributed workers](architecture/distributed-workers.md) and one active orchestrator | Implemented, waits for the owner's review |
| 2C | Retry policies and management of failed steps | Not started |
| 2D | Observability, performance and reliability | Not started |
| 2E | Scheduling of workflows | Not started |

Planned technologies, by phase: React Flow in 3, and JWT sign-in, roles, Prometheus and Grafana in 5.
WebSockets arrive with the first feature that needs live updates.
