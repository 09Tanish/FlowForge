# Benchmark of recovery runs, milestone 2C.4

Measured on 2026-12-25 on **one machine with 4 virtual cores** (Intel Xeon, 2.1 GHz) and 15 GiB. PostgreSQL 17.12 and Redis 8.12.2 run in Docker with the settings of the tests, and share the cores
with everything else. Nothing heavy ran meanwhile. These are measurements, not guarantees.

```bash
uv run python tests/benchmarks/recovery_runs.py [sizes] [outputs] [chains] [together] [history] [throughput]
```

Four numbers are the **median, P95, P99 and the longest**, in milliseconds unless something else is named. Each is a complete request to the API in the same process, with its transaction, checks and
JSON. The way through a real network connection isn't included. The runs were really executed, or are copies of one with every row.

## In short

| Question | Answer |
| --- | --- |
| How long does it take to continue a run? | 21 ms with 10 steps, 31 with 100, 95 with 1,000 and **845 with 10,000** |
| Does the time grow faster than the run? | No. Ten times the steps took 1.5, 3.1 and 8.9 times as long. Always 14 statements. |
| **Is one transaction longer than 100 ms?** | **Yes, with large runs**: 818 ms in the middle with 10,000 steps, 957 at most. [What it blocks](#size-of-the-run) |
| Are large results copied? | No. A run with 20 MB of results added nothing for them. |
| Do long chains get slower? | No. The same with 11, 101 and 1,001 runs. |
| Many requests at once | 100 for the same run: one new run, 0.65 s for all. No deadlock. |
| The list of failures with 100,000 of them | First page 9 to 10 ms, as before. **The filter `recovered=true` took 99 ms when 50,000 were continued.** |
| Does the engine execute recovery runs as fast? | 140 steps in a second instead of 146 to 147, so 4 to 5 % fewer |

## Size of the run

Parallel steps after a start, of which half have succeeded and one has failed. The rest was never executed.

| Steps | 10 | 100 | 1,000 | 10,000 |
| --- | --- | --- | --- | --- |
| Continue it | 20.8 / 23.5 / 24.1 / 24.5 | 30.5 / 34.2 / 44.7 / 45.2 | 95.4 / 182.1 / 187.7 / 187.7 | **844.5 / 975.9 / 976.0 / 976.1** |
| Its transaction, median | 16.9 | 25.9 | 89.5 | **817.7** |
| Preview, median | 12.6 | 16.9 | 58.0 | 585.8 |
| Ask again, median | 8.9 | 11.6 | 19.5 | 82.3 |
| Statements to continue, to preview | 14, 7 | 14, 7 | 14, 7 | 14, 7 |
| Most memory in the API | 0.4 MB | 1.0 MB | 7.6 MB | 76.2 MB |
| Saved in PostgreSQL | 1.7 KB | 17.1 KB | 185.7 KB | 1.9 MB |

- An earlier series needed 822 ms for 10,000 steps, so it is repeatable.
- **What the long transaction blocks:** archiving the same workflow, and another request to continue the same run. Both wait. Other runs, workers and the orchestrator don't, because the new run isn't
  visible before the end and the old one isn't locked. So the limit of 100 ms, which protects busy runs, doesn't matter here. It is still [recorded](../TECHNICAL_DEBT.md).
- Creating a normal run also saves all of its steps in one transaction.

## Large results

A run with 40 steps, of which 20 have succeeded, each with a result of this size. 10 requests each.

| Each result | 1 byte | 250 KB | 1 MB |
| --- | --- | --- | --- |
| Continue it, median | 23.5 | 33.9 | 60.2 |
| `step_outputs` grows by | 0 | 0 | 0 |
| `runs` grows by | – | 254 KB | 1,015 KB |
| From the start to the end of its first step | 105 | 92 | 111 |
| Most memory in the API | 0.6 MB | 1.3 MB | 4.8 MB |

What grows is the **input of the run**, which had the same size here and is copied. It has at most 1 MB. The API never loads it for this: PostgreSQL copies it. The higher memory comes from the answer,
which contains the input.

## Long chains

Runs with 100 steps that continue each other. The reused results are in the first one.

| Runs in the chain | 11 | 101 | 1,001 |
| --- | --- | --- | --- |
| Continue the last one | 31.9 / 92.6 / 118.8 / 125.4 | 30.8 / 36.0 / 40.7 / 44.2 | 35.6 / 38.0 / 40.8 / 41.9 |
| A page of the chain, asked for the first run | 7.1 / 9.0 / 10.2 / 12.3 | 8.4 / 10.3 / 11.7 / 12.0 | 8.2 / 9.8 / 10.5 / 11.4 |
| The same, asked for the last | 6.8 / 8.8 / 9.7 / 11.7 | 8.2 / 10.9 / 12.4 / 12.8 | 8.2 / 10.1 / 10.7 / 11.8 |
| The last run | 4.4 / 5.9 / 7.2 / 9.4 | 4.7 / 6.5 / 8.9 / 9.8 | 4.3 / 5.8 / 6.3 / 7.5 |
| Its steps, with the names of their sources | 8.1 / 10.1 / 11.5 / 16.2 | 8.2 / 10.0 / 10.3 / 12.3 | 8.4 / 10.1 / 10.4 / 11.0 |

The first line has 10 requests for 11 runs, and 50 for the others. The chain was built with real requests, one after another.

## Many requests at once

100 requests at the same moment. The API has 5 connections and up to 5 more, so most wait for one.

| | All answered after | The longest | Waiting for a lock, at most |
| --- | --- | --- | --- |
| The same run, 10 steps | 0.65 s | 568 | 12 |
| 100 runs with 10 steps | 1.00 s | 916 | 0 |
| The same run, 1,000 steps | 2.15 s | 2,060 | 8 |
| 100 runs with 1,000 steps | **8.16 s** | **8,072** | 0 |

No request failed, there was no deadlock, and each run was continued exactly once. The last line is the work itself: 100,000 steps, planned by one Python process.

## Many failures

100,000 failed runs, of which 20 or 50,000 were continued. 300 requests each, 30 for the slow one.

| First page | 20 continued | 50,000 continued |
| --- | --- | --- |
| Of the failures | 9.4 / 10.7 / 12.4 / **95.3** | 10.2 / 11.6 / 12.6 / 13.5 |
| `recovered=false` | 11.4 / 13.3 / 14.4 / 14.8 | 11.5 / 13.4 / 14.2 / 15.6 |
| `recovered=true` | 8.1 / 10.0 / 10.8 / 12.5 | **99.4 / 103.4 / 104.0 / 104.2** |
| `recovered=true&code=rate_limited` | 8.5 / 10.5 / 11.7 / 13.2 | 10.9 / 12.7 / 14.0 / 15.2 |
| Of all runs | 7.2 / 8.5 / 10.3 / **99.8** | 6.9 / 8.5 / 9.8 / 10.5 |
| One failure, with the short preview | 12.1 / 14.4 / 15.4 / 17.4 | 13.0 / 15.2 / 16.6 / 19.2 |
| Its chain | 6.4 / 8.0 / 9.3 / 9.8 | 6.4 / 8.5 / 9.6 / 10.3 |

- **`recovered=true` with very many continued runs** is slow because PostgreSQL collects all of them before it sorts. The goal of 50 ms was for the page without a filter. What people need every day is
  `recovered=false`, which is fast. Not corrected, because 50,000 continued runs are far away.
- The single requests of 95 and 100 ms are [pauses of Python](phase-2c3.md#the-list) in the measuring process, as in 2C.3.
- Continuing one of them beside all the others: 21.0 / 24.6 / 25.3 / 29.1.

## Steps per second

200 runs with 21 steps in a row, one orchestrator and two workers with a node that does nothing. New runs, then recovery runs that also take over 200 steps each, then new ones again:

| | Steps per second |
| --- | --- |
| New runs | 146 |
| Recovery runs | 140 |
| New runs again | 147 |

One series. The difference is within what [other measurements](phase-2c2.md#without-retries) scatter, but the direction makes sense: each worker loads a run with
about 220 steps instead of 21.
