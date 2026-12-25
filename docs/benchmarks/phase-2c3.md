# Benchmark of the list of failures, milestone 2C.3

Measured on 2026-12-25 on **one machine with 4 virtual cores** (Intel Xeon, 2.1 GHz) and 15 GiB. PostgreSQL 17.12 runs in Docker with the settings of the tests, and shares the
cores with the API. Nothing else heavy ran meanwhile. These are measurements, not guarantees.

```bash
uv run python tests/benchmarks/failed_runs.py [listing] [steps] [definitions] [writing]
```

Four numbers are the **median, P95, P99 and the longest**, in milliseconds. Each is a complete request to the API in the same process, with its transaction, checks and JSON.
The way through a real network connection isn't included. The goal is from the [plan](../architecture/phase-2c-readiness.md#benchmarks), which was accepted before anything was built.

## In short

| Measurement | Goal | Result |
| --- | --- | --- |
| First page, with 100,000 failed runs | ≤ 50 ms | **PASS** for 99 %: 9.8 / 12.8 / 15.1 ms. **The longest of 300 took 98.4 ms.** |
| The same with 20 on a page, as in the web interface | ≤ 50 ms | **PASS**: 8.6 / 11.6 / 13.2 / 19.5 ms |
| A page far behind | None | As fast as the first one: 10.7 / 13.5 / 14.7 / 16.0 ms for the 1,981st |
| Every filter that finds something | None | 7.5 to 40 ms in the middle, up to 61 ms |
| Search for the failures of a workflow with 100,000 successful runs and none that failed | None | **56 / 69 / 73 / 74 ms** |
| A page with 20 different workflows of 10,000 steps each | None | **531 / 634 / 676 / 678 ms**. [Why](#names-of-steps) |
| Saving a failed run | None | No difference that can be measured |

## The list

200,000 runs, of which 100,000 have failed: 60,000 because of a refusal that isn't tried again, 30,000 after a retry, and rare ones. Half of them were reviewed. Every failure is a
copy of one that the engine really produced.

| | 300 requests each |
| --- | --- |
| A database without failures | 4.7 / 6.9 / 7.7 / 10.5 |
| **First page of 50** | **9.8 / 12.8 / 15.1 / 98.4** |
| First page of 20 | 8.6 / 11.6 / 13.2 / 19.5 |
| First page of 100 | 16.4 / 19.2 / 21.4 / 105.3 |
| The 1,981st page of 50 | 10.7 / 13.5 / 14.7 / 16.0 |
| One failure | 5.2 / 7.4 / 8.3 / 10.5 |
| Saving a review | 5.7 / 7.0 / 8.1 / 9.2 |

Reading all 1,000 pages of 100 one after another took 17.1 s. Every failure was there exactly once.

**The single requests of about 100 ms** are pauses of Python in the process that measures, as in [2C.2](phase-2c2.md#pauses-of-python). Of 900 pages of 100, five took 93 to 115 ms, and in each of
them a complete garbage collection took 82 to 104. After `gc.freeze()` the longest of 900 took 18 ms.

**The real API doesn't have them**, because much less is loaded there: the longest of 8,000 requests to its container took 16.6 ms, with few failures in the database. So nothing was changed.

### Filters

| Filter | Found | |
| --- | --- | --- |
| `review=open` | 50 and more | 10.2 / 13.2 / 14.7 / 19.4 |
| `review=resolved` | 50 and more | 10.7 / 13.9 / 15.3 / 16.4 |
| `review=investigating` | 20 | 11.1 / 14.7 / 16.7 / 18.0 |
| `review=ignored` | 0 | 9.2 / 12.3 / 13.4 / 14.2 |
| `code=service_failed` | 50 and more | 10.4 / 13.6 / 14.5 / 15.2 |
| `code=rate_limited` | 20 | 8.9 / 11.7 / 12.4 / 12.7 |
| `code=timeout` | 0 | 6.9 / 9.0 / 9.7 / 10.0 |
| `reason=not_in_policy` | 50 and more | 10.5 / 13.9 / 15.1 / 17.6 |
| `reason=outcome_unknown` | 20 | **30.0 / 42.0 / 44.3 / 55.3** |
| `reason=time_exhausted` | 0 | 26.7 / 31.5 / 37.2 / 43.2 |
| `reason=deadline_exceeded` | 20 | **40.2 / 47.0 / 52.6 / 61.3** |
| A workflow with many failures | 50 and more | 10.1 / 12.6 / 13.4 / 15.7 |
| A workflow with few | 20 | 7.5 / 9.3 / 10.0 / 10.9 |
| A workflow with 100,000 runs, of which none failed | 0 | **56.2 / 69.1 / 72.6 / 73.8** (30 requests) |
| A workflow that doesn't exist | 0 | 6.1 / 8.2 / 8.9 / 10.8 |
| Open, `retries_exhausted` and `service_failed` | 50 and more | 14.1 / 19.1 / 21.4 / 25.1 |
| Open, `not_in_policy` and `authentication_failed` | 0 | 11.5 / 15.2 / 17.6 / 18.6 |

The bold ones have no index of their own: PostgreSQL reads all failed attempts, or all runs of the workflow, once. That grows with the number of failures. An index for each would make them fast,
and every failure a little slower to save. With 100,000 failures it isn't worth it yet.

### A code and a reason

**The first measurement was much slower** for two filters. PostgreSQL assumed that a code says nothing about the reason, so it expected few failures with both, and
collected all of them instead of stopping after the first page.

| Filter | Before | With the statistics of migration `0006` |
| --- | --- | --- |
| Open, `retries_exhausted` and `service_failed` | **230 / 251 / 278 / 289** (30 requests) | 14.1 / 19.1 / 21.4 / 25.1 |
| `reason=not_in_policy` | 44.2 / 51.8 / 54.4 / 60.8 | 10.5 / 13.9 / 15.1 / 17.6 |

`CREATE STATISTICS` tells PostgreSQL which codes and reasons occur together. It needs no space worth mentioning and no work when a failure is saved, only when PostgreSQL analyses the table,
which it does by itself. A test fails without it. The accepted design didn't have this.

## Steps

| | |
| --- | --- |
| Attempts of a step with 13 | 4.0 / 6.5 / 6.9 / 7.4 |
| Attempts of a step with 1,000: the first 50 | 5.1 / 6.5 / 7.9 / 9.4 |
| A page of 50 runs with 100 failed steps each, of which 20 are shown | 59.8 / 82.8 / 129.4 / 147.6 (30 requests) |

## Names of steps

The name and the type of a failed step are only in the workflow that ran. PostgreSQL has to read its complete text to find them.

| | |
| --- | --- |
| 50 failures of one workflow with 10,000 steps (2.0 MB) | 34.8 / 39.3 / 44.0 / 50.7 |
| 1 failure of such a workflow | 33.9 / 39.6 / 44.0 / 44.8 |
| 20 failures of 20 different ones | **530.6 / 633.7 / 676.2 / 678.1** (30 requests) |
| 50 failures of 50 different ones | **1,291 / 1,590 / 1,708 / 1,714** |

Each version is read once, however many of its runs have failed. So this needs many **different** workflows of the largest allowed size on one page, about 26 ms for each.
It is a [known limit](../KNOWN_ISSUES.md). If such workflows become usual, the names can be saved with the steps.

## Saving a failure

2,000 failed runs saved at once, ten times with the three new indexes and ten times without, in turns:

| | Together, ms |
| --- | --- |
| With | 1,502 / 1,857 / 1,906 / 1,918 |
| Without | 1,533 / 1,957 / 2,111 / 2,150 |

The difference is smaller than the scatter. These are copies made by PostgreSQL. The engine needs much longer for each run, so the indexes matter even less there.

| Size with 100,000 failed runs | |
| --- | --- |
| `ix_runs_failed` | 10 MB |
| `ix_step_attempts_failed` | 4.7 MB |
| `ix_step_attempts_failed_code` | 6.0 MB |
| `step_attempts` itself | 123 MB |
| 50,000 reviews | 4.2 MB, and 2.2 MB for their key |

## Not measured

- Several people who read the list at the same time, and the list while the engine is busy. The list takes no locks, so it can't delay a run, but it uses the same processor and connections.
- More than 100,000 failures, and a real network between browser and API.
