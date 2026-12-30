# Phase 2D.4: what happens when something breaks

Measured on 2026-12-28 on a machine with 4 cores and 16 GB, in a cloud container. **Other development ran beside it** (load average 5 to 19), so times are longer than on a quiet machine.
Every result is in [phase-2d4.jsonl](phase-2d4.jsonl), also those of rounds that failed. The scenarios are described in the [plan](../architecture/reliability-testing.md#failure-matrix).

```bash
uv run python tests/reliability/scenarios.py R1 R2 --rate 20
```

Each scenario has disposable containers, real processes and a load of small runs. At the end it checks A1 to A7: every run has ended, the events give the saved state, one accepted result for each step, nothing executed twice that must not be, nothing left behind, a small run is as fast as before, no secret in a log.
**A1 to A7 held in every round that got to its end.** What failed are times.

## Results

| | Scenario | Result | Repaired, and what was measured |
| --- | --- | --- | --- |
| R1 | A worker is killed | **PASS** | Losses noticed 0.37 s after the lease. Next step ended after 0.17 s. |
| R2 | The active orchestrator is killed | **PASS** | Next step after 0.17 s |
| R3 | The active orchestrator stands still for 30 s | **PASS** | Next step after 1.0 s |
| R4 | PostgreSQL away for 60 s | **PASS** | Next step 0.06 s after it was back, 6 attempts were lost and repeated, 63 lines in the log. 28 requests without an answer. |
| R5 | Redis away for 60 s | **PASS** | Next step after 0.08 s, backlog gone after 2.7 s. No attempt lost. |
| R6 | Redis emptied again and again | **PASS** | Next step after 0.84 s |
| R7 | Another client takes 77 connections | **PASS** | Next step after 0.41 s. The leader stayed. |
| R8 | PostgreSQL slower by 20, 100, 500 ms for each packet | **PASS** | No attempt lost. 3.0, 0.8 and 0.1 steps per second. |
| R9 | A worker without network | **PASS** in the integration tests | `test_a_worker_loses_postgresql_for_too_long`, `test_one_worker_loses_redis` |
| R10 | 4,984 copies of messages | **PASS** | Nothing executed twice |
| R11 | Messages later than the lease | **PASS** | The same |
| R12 | A result of an old attempt | **PASS** in the integration tests | `test_a_late_result_never_replaces_a_newer_one` |
| R13 | All workers stand still for 15 s | **FAIL**, 4 of 4 rounds | [Below](#r13-all-workers-stand-still) |
| R14 | A worker is killed every 5 s, for 60 s | **PASS** | 34.1 steps per second, undisturbed 35.4. 7 crashes, 6 lost attempts. |
| R15 | 6,000 runs at once | **PASS** | All ended, none started before an older one. [Limits of this test](#r15-6000-runs-at-once). |
| R16 | Nodes that never end | **PASS** | 39 runs failed as they should, 8 restarts of full workers, the others went on |
| R17 | A storm of retries | **PASS** in the integration tests | `test_new_runs_beside_many_due_retries` |
| R18 | 1,000 running runs of 200 steps cancelled at once | **PASS on a quiet machine**, 2 of 2 rounds. FAIL on a busy one, 4 of 4. | [Below](#r18-1000-runs-are-cancelled) |
| R19 | Somebody locks one run for 9 s, again and again | **FAIL** | [Below](#r19-somebody-locks-one-run) |
| R20 | A chain of recovery runs is interrupted | **PASS** in the integration tests | `test_a_failure_while_creating_leaves_no_trace`, `test_a_worker_crashes_during_a_recovery_run` |

### With 10 minutes

`uv run python tests/reliability/scenarios.py R4 --outage 600`, and the same for R5 and R14. All three ran at the same time on one machine, with the code after 2D.3.

| | Scenario | Result | Repaired, and what was measured |
| --- | --- | --- | --- |
| R4 | PostgreSQL away for 10 minutes | **PASS** | Next step 12.9 s after it was back, backlog gone after 13.0 s. No attempt lost, 47 lines in the log. |
| R5 | Redis away for 10 minutes | **PASS** | Next step after 0.07 s, backlog gone after 7.4 s. No attempt lost. |
| R14 | A worker is killed every few seconds, for 10 minutes | **PASS** | 137.7 steps per second, undisturbed 140.3. 87 crashes, 104 lost attempts, all repeated. |

## Failures

### R13: all workers stand still

Finding [F-25](../TECHNICAL_DEBT.md#f-25-p3-if-all-workers-stand-still-at-once-a-lost-attempt-is-noticed-late). The goal is 2 seconds after the lease.

| Round | Each lost attempt noticed after | Transactions that PostgreSQL ended |
| --- | --- | --- |
| 1 | At most 10.32 s | Not recorded |
| 2 | 5.22, 5.24 s | 6 |
| 3 | 1.47, 1.53, 10.34 s | 3 |
| 4 | 0.65, 0.66, 1.15, 10.24, 10.27 s | 3 |

The counts of rounds 3 and 4 are the differences to the round before, because the log of PostgreSQL goes on. All attempts were repeated, and nothing was executed twice that must not be.

### R18: 1,000 runs are cancelled

Finding [F-26](../TECHNICAL_DEBT.md#f-26-p3-cancelling-1000-large-runs-is-close-to-its-limit). The proposed limit was 10 seconds. With 20 requests at the same time it took **10.3, 19.4, 23.2 and 17.2 s** beside other development, and **8.7 and 8.5 s** when nothing else ran, with the code after 2D.3. All 1,000 were cancelled each time, and no step began afterwards.
Each cancellation writes the end of about 200 steps, so 200,000 rows change.

### R19: somebody locks one run

Known since 2B, and the reason for [proposal 0015](../decisions/0015-locked-runs.md). With 8 workers and three locks of 9 seconds in a row, 122 small runs beside it took **11.7 s in the median, 24.4 s in P99 and 26.8 s at most**. The goal is 1 second. This is more than the 8.7 s known so far,
because the older tests locked the run once.

## Notes about the method

These rounds didn't count, because the test itself was wrong. They are in the raw data.

- **R15, first round:** it stopped waiting after 300 seconds. 6,000 runs need longer on this machine (509 s with everything around). It now fails if none ends for a minute.
- **R16, first round:** 8 nodes that hang are too few to fill a worker with 4 places, so none had to restart.
- **R18:** two rounds broke off in the preparation, because starting 1,000 runs took 62 seconds and it allowed 60.

### R15: 6,000 runs at once

The runs had one step, and ended faster than new ones started. So at most 9 were active at the same time, and **the limit of 1,000 active runs wasn't reached here**. `test_no_more_runs_than_allowed_are_active` tests it, with a lower limit. R18 had 1,000 active runs.
