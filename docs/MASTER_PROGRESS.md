# Progress of the continuous run

Branch `work/flowforge-complete`, from `5a0b0d5` (end of 2D.1). Merged into `main` on 2026-12-30 with [PR 19](https://github.com/09Tanish/FlowForge/pull/19), as `80250d3`, after all eight CI jobs had passed. **The owner accepted 2E and Phases 3 to 5 on the same day**: [record](acceptance/phases-2e-to-5-acceptance.md).

PENDING, IN PROGRESS, IMPLEMENTED (built), VERIFIED (its checks passed), BLOCKED, DEFERRED. **Verified isn't accepted**: only the owner accepts.

| Milestone | Status | Evidence |
| --- | --- | --- |
| 2D.1 Metrics | VERIFIED, **accepted by the owner on 2026-12-28** with documented limitations | [Report](reviews/phase-2d1-acceptance-report.md) |
| 2D as a whole | **Accepted by the owner on 2026-12-29** with documented limitations | [Record](acceptance/phase-2d-acceptance.md) |
| 2D.2 Timeline and logs | VERIFIED | [Guide](development/slow-runs.md), [benchmark](benchmarks/phase-2d2.md), `test_run_timeline.py`, `test_events_in_logs.py` |
| 2D.3 Performance | VERIFIED: one large run 67 % faster. The correction for a locked run was [tried and refused](benchmarks/phase-2d-locked-runs.md). | [Benchmark](benchmarks/phase-2d3.md), [decision 0015](decisions/0015-locked-runs.md) |
| 2D.4 Limits and failures | VERIFIED: 18 of 20 scenarios pass, two have a finding | [Results](benchmarks/phase-2d4.md) |
| 2D.5 Backup | VERIFIED | [Benchmark](benchmarks/phase-2d5.md#backup), `test_backup.py` |
| 2D.5 Endurance | VERIFIED: 30 minutes, 2 hours and [8 hours](benchmarks/phase-2d5.md#the-8-hours-that-passed). The first 8 hours failed because of [the test itself](benchmarks/phase-2d5.md#why-the-8-hours-failed). | [Benchmark](benchmarks/phase-2d5.md) |
| 2E Scheduling | VERIFIED | [Design](architecture/scheduling.md), [decision 0014](decisions/0014-scheduling.md), `test_schedules.py` |
| 3 Visual builder | VERIFIED | [Guide](development/builder.md), [screenshots](demonstrations/phase-3/), end-to-end tests |
| 4 Integrations | VERIFIED with local services. **Real ones: NOT RUN.** | [Connectors](architecture/connectors.md), [decision 0016](decisions/0016-connectors.md), `test_integrations.py`, [screenshots](demonstrations/phase-4/) |
| 5 Security | VERIFIED | [Security](architecture/security.md), [decision 0017](decisions/0017-sign-in-and-roles.md), `test_sign_in.py` |
| 5 Production readiness | IMPLEMENTED, tried locally | [Deployment](development/deployment.md#what-was-tried) |
| 5 Retention | VERIFIED: [complete regression](reviews/final-test-report.md) | [Design](architecture/retention.md), [decision 0018](decisions/0018-retention.md), **accepted by the owner on 2026-12-29**, `test_retention.py` |
