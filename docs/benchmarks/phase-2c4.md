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

## The benchmarks of 2C, once more

All goals of the [plan](../architecture/phase-2c-readiness.md#benchmarks), measured again with this release. Before: [2C.2](phase-2c2.md) and [2C.3](phase-2c3.md).

| Measurement | Goal | Now | Before |
| --- | --- | --- | --- |
| Looking for due steps, with 100,000 waiting: in PostgreSQL | ≤ 1 ms | **PASS**: 0.04 / 0.06 / 0.07 / 0.07 | 0.04 / 0.07 / 0.08 / 0.09 |
| 10,000 due steps are ready, in three shapes | ≤ 5 s | **PASS**: 1.48, 1.10, 0.99 s | 1.59, 1.27, 1.20 s |
| The longest transaction of it | ≤ 100 ms | **PASS**: 41 | 46 |
| A pass of the dispatcher beside 100,000 parked runs | ≤ 5 ms | **PASS**: 1.4 / 2.2 / 2.5 / 2.8 | 1.7 / 2.6 / 3.2 / 5.7 |
| From due to ready, 50 in a second | ≤ 1 s for 99 % | **PASS**: 272 / 497 / 521 / 532 | 273 / 501 / 524 / 537 |
| Cancelling a run with 9,999 waiting steps, 5 times | ≤ 1 s | **PASS**: 255 at most | 270 at most |
| First page of 100,000 failures | ≤ 50 ms | **PASS** for 99 %: [above](#many-failures). One of 300 took 95. | 10 in the middle, one of 300 took 98 |
| Transactions per second while nothing happens | ≤ 12 | **PASS**: 10.9 | 11.2 |
| 10,000 runs due at once: messages that wait, transactions over 100 ms, attempts twice | ≤ 20, none, none | **PASS**: 17, none, none | The same |
| A small new run beside them | None | **29.5 s in the middle, 59 at most** | 30 to 32, up to 64 |
| Steps per second without retries, compared with 2B | At most 5 % fewer | **PASS over all rounds**: 1.6 to 4.2 % fewer. **FAIL in the first of three series**: 5 to 13 % fewer. [Below](#compared-with-2b) | 0.3 % fewer to 5.1 % more, compared with 2C.1 |

### Compared with 2B

One orchestrator and four workers, workflows without retries. Three series of four rounds, in which both releases took turns. Steps per second, the median:

| Load | 2B | Now | All rounds | Each series |
| --- | --- | --- | --- | --- |
| One chain of 100 steps | 53 | 51 | −4.2 % | −5.4, –, −5.7 |
| One fan-out of 1,000 steps | 128 | 126 | −1.6 % | **−11.7**, −1.2, −4.0 |
| 40 fan-outs of 25 steps | 256 | 247 | −3.5 % | **−13.3**, −3.5, −3.3 |
| 100 chains of 10 steps | 216 | 210 | −2.4 % | **−10.8**, −5.5, +7.5 |

- **This release is a little slower than 2B, and close to the limit of 5 %.** The first series was clearly outside, and no reason for it was found. So it is part of the numbers here.
- Rounds of the same release differ by up to 40 %, more than the releases do.
- The second series also had 2C.1 and 2C.3. 2C.4 was 1 to 5 % slower than 2C.3 there. New since then: a worker asks where the results of the steps before are, and PostgreSQL checks the trigger
  for old engines when a run changes. A step needs 0.1 to 0.6 more statements than in 2B, of 15 to 23.

What could be done about the waiting new runs was tried with prototypes: [decision 0012](../decisions/0012-fairness-after-an-outage.md).

## The web interface

In Chromium, with the complete stack in containers on the same machine. A cancelled run of which a few steps had succeeded, 5 times each. Milliseconds: the median, and in brackets the range.

| Steps | 10 | 100 | 1,000 | 10,000 |
| --- | --- | --- | --- | --- |
| Opening the page of the run | 165 (157 to 202) | 163 (156 to 179) | 151 (147 to 186) | 164 (158 to 222) |
| Until it shows what would be reused | 205 (193 to 300) | 226 (210 to 264) | 253 (247 to 294) | **997 (980 to 1,055)** |
| Opening the dialog | 35 (29 to 55) | 39 (35 to 55) | 54 (37 to 64) | 45 (38 to 61) |
| From the click to the page of the new run | 77 (72 to 90) | 73 (72 to 79) | 136 (135 to 180) | **847 (831 to 929)** |
| Until it shows the reused steps | 109 (102 to 119) | 110 (102 to 112) | 171 (168 to 215) | 880 (867 to 962) |

The page itself is there at once in every size. Meanwhile the preview says that it is loading, and the button says "Starting".
