# Remaining work

What is required and not verified yet. A line is removed only when its evidence is in [the progress](MASTER_PROGRESS.md). Optional ideas are in [another list](POST_IMPLEMENTATION.md).

| | Requirement | Source | Status |
| --- | --- | --- | --- |
| 2D.2 | `GET /runs/{id}/timeline`, 1,000 steps P95 ≤ 200 ms, 10,000 steps work | [Design](architecture/distributed-tracing.md) | IMPLEMENTED |
| 2D.2 | Events with fixed names in the log, request ID with the run, no secret | The same | IMPLEMENTED |
| 2D.3 | Design for a locked run (O-6), **to the owner before it is built** | [Proposal 0015](decisions/0015-locked-runs.md) | IMPLEMENTED, waits for the owner |
| 2D.3 | Trials for one large run (O-7), large results (K) | The same | PENDING |
| 2D.4 | Warning about the limit of connections, F-10, memory of Redis, 503 after a lost connection, `test_redis_restarts_while_steps_are_sent` | [Debt](TECHNICAL_DEBT.md) | PENDING |
| 2D.4 | R1 to R20, dashboards, alerts | [Plan](architecture/reliability-testing.md) | PENDING |
| 2D.5 | 30 minutes, 2 hours, 8 hours, backup script, draft of the acceptance | The same | PENDING |
| 2E | F-12 first half, unreadable run visible, scheduling | [D-2](IMPLEMENTATION_DECISIONS.md#d-2-scheduling-2e) | IN PROGRESS |
| 3 | Visual builder | [D-3](IMPLEMENTATION_DECISIONS.md#d-3-the-builder-3) | IN PROGRESS |
| 4 | Connectors, credentials, webhooks, `Retry-After`, handlers that can't be stopped | [D-4](IMPLEMENTATION_DECISIONS.md#d-4-connectors-credentials-and-webhooks-4) | BUILT in the backend, waits for the owner. No entering of results by hand, no web pages |
| 5 | Sign-in, roles, audit, limits, F-11, `/docs`, F-16, F-12 second half, deployment guide | [D-5](IMPLEMENTATION_DECISIONS.md#d-5-sign-in-and-roles-5) | PENDING |

## For the owner

| Decision | Needed for |
| --- | --- |
| Policy for retention, sensitive data and credentials | Use by several people |
| Opening `API_RETRIES_ENABLED` | Retries and recovery in normal use |
| A machine that stays on for 8 hours, if this one doesn't | Acceptance of 2D |
| Push and CI again | Pull requests |
