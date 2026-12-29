# Phase 2D acceptance

**Status: draft. NOT accepted.** Written on 2026-12-28 for the owner. 2D.1 was accepted before, with documented limitations.

> **Limit on independence.** The same AI session designed, wrote and tested 2D, with helpers of the same kind. No person has reviewed it.

## What was required and what exists

The conditions are those of the [plan](../architecture/phase-2d-readiness.md#milestones).

| | Condition | State | Evidence |
| --- | --- | --- | --- |
| 2D.1 | Metrics, tested, overhead not above 5 % | Accepted | [Report](../reviews/phase-2d1-acceptance-report.md) |
| 2D.2 | The timeline answers why a run is slow | PASS | `test_run_timeline.py` |
| 2D.2 | 1,000 steps P95 ≤ 200 ms, 10,000 work | PASS: 43.8 ms, 351.5 ms | [Benchmark](../benchmarks/phase-2d2.md) |
| 2D.2 | No secret in any new entry | PASS | `test_events_in_logs.py` |
| 2D.3 | Beside a locked run P99 ≤ 1 s, **or a report why not** | **Not met: 24.4 s** with repeated locks. The report is the [proposal](../decisions/0015-locked-runs.md). | [R19](../benchmarks/phase-2d4.md#r19-somebody-locks-one-run) |
| 2D.3 | Trials for one large run, kept only with 30 % gain | PASS: +67 %, nothing else provably slower | [Benchmark](../benchmarks/phase-2d3.md) |
| 2D.4 | All 20 scenarios PASS or have a finding with a number | PASS: 18 pass, R18 only on a quiet machine (F-26). R13 is F-25, R19 is proposal 0015. | [Results](../benchmarks/phase-2d4.md) |
| 2D.4 | Dashboards and alerts as files | PASS | [Monitoring](../development/monitoring.md), `alerts.test.yml` |
| 2D.5 | 30 minutes | PASS. The first attempt failed because of full caches, not a leak. | [Benchmark](../benchmarks/phase-2d5.md#endurance) |
| 2D.5 | 2 hours | PASS | [Benchmark](../benchmarks/phase-2d5.md) |
| 2D.5 | 8 hours | PASS in the complete repetition. The first attempt failed because [the test compared wrongly](../benchmarks/phase-2d5.md#why-the-8-hours-failed). | [Benchmark](../benchmarks/phase-2d5.md#the-8-hours-that-passed) |
| 2D.5 | Backup restored on another server | PASS | `test_backup.py`, [100,001 runs](../benchmarks/phase-2d5.md#backup) |

## Questions for the owner

| Question | Recommendation |
| --- | --- |
| Is a lost attempt that is noticed after 10 seconds acceptable, if **all** workers stand still at once (F-25)? | **Yes**, until 0015 is decided. Nothing is lost. |
| Is it acceptable that cancelling 1,000 large runs takes 9 seconds, and up to 23 beside other work (F-26)? | **Yes** |
| May [proposal 0015](../decisions/0015-locked-runs.md) be tried? | **Yes**, with its own rules for keeping it |
| Is 2D accepted? | The three long tests have passed. Open are the goal beside a locked run (2D.3) and the questions above. **Yes**, with these limitations. |

`API_RETRIES_ENABLED` stays `false`, whatever is decided here.
