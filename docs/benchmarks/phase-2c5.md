# Benchmark of fairness after an outage, milestone 2C.5

Measured on 2026-12-26 on **one machine with 4 virtual cores** (Intel Xeon, 2.1 GHz) and 15 GiB. PostgreSQL 17.12 and Redis 8.12.2 run in Docker with the settings of the tests, and share the cores
with everything else. Nothing heavy ran meanwhile. These are measurements, not guarantees.

```bash
uv run python tests/benchmarks/retries.py [waiting] [waking] [cancelling] [latency] [storm] [long_storm] [crowd]
```

*Before* is `main` at `380dd3d`, *now* is this milestone. Both took turns, with the same script. After most of these measurements, one thing was
[changed](#choosing-what-to-send): without retries, the dispatcher uses a simpler query. What it touches was measured again, and is marked *final code*. Four numbers are the **median, P95, P99 and the longest**. In the storms and the crowd, one orchestrator
and four workers run as processes of their own.

## The goals of decision 0012

| Goal | Before | Now | Result |
| --- | --- | --- | --- |
| [Storm](#storm): a small new run takes at most 2 s, for 99 % | 67.61 s | 0.95, 0.84 and 0.99 s | **PASS** |
| Storm: all retries end at most 15 % later | 70.3 s | 68.5, 69.8 and 71.1 s | **PASS** |
| [Crowd](#crowd): neither kind stops for longer than 15 s | 8.6 to 9.5 s | 0.4 s at most | **PASS** |
| Crowd: all runs together take at most 5 % longer | 144.8 s | 147.2 s, **1.6 % longer** | **PASS** over six pairs. One of the six was 8.8 % longer. |
| A pass of the dispatcher beside 100,000 parked runs, at most 5 ms | 1.5 / 2.5 / 2.8 / 3.4 | 1.7 / 2.4 / 2.9 / 3.4 | **PASS** |
| From due to ready beside idle workers, at most 1 s | 257 / 502 / 529 / 538 ms | 270 / 503 / 525 / 534 ms | **PASS** |

## Storm

10,000 runs with one due step each. Every two seconds somebody starts a small run.

| | Before | Now | Now, again | Final code |
| --- | --- | --- | --- | --- |
| A small new run, seconds | 34.71 / 64.93 / 67.61 / 68.29 | **0.60 / 0.89 / 0.95 / 0.97** | 0.61 / 0.83 / 0.84 / 0.85 | 0.64 / 0.89 / 0.99 / 1.04 |
| All retries have ended | 70.3 s | 68.5 s | 69.8 s | 71.1 s |
| The last one became ready | 5.8 s | 62.1 s | 63.4 s | 64.1 s |
| Transactions that wake | 100 | 147 | 149 | 150 |
| Each of them, ms | 29.0 / 44.9 / 50.4 / 54.3 | 36.1 / 51.2 / 59.1 / 61.1 | 36.3 / 52.6 / 60.0 / 63.1 | 37.1 / 57.0 / 65.9 / 71.4 |
| Messages that waited in Redis, at most | 17 | 16 | 16 | 18 |
| Transactions longer than 100 ms | 0 | 0 | 0 | 0 |

The due steps wait as `waiting` instead of `ready` now. That is the same time for people, in another state. Each run succeeded and each second attempt was executed exactly once.

## Crowd

6,000 new runs wait to start, and after eight seconds 1,000 retries become due. Six pairs, in the order in which they were measured, the last one with the final code:

| | 1 | 2 | 3 | 4 | 5 | 6 | Mean |
| --- | --- | --- | --- | --- | --- | --- | --- |
| All new runs, before | 146.8 s | 133.2 s | 141.0 s | 150.0 s | 154.0 s | 143.9 s | **144.8 s** |
| All new runs, now | 142.5 s | 144.9 s | 146.1 s | 151.9 s | 156.0 s | 141.8 s | **147.2 s** |
| Difference | −2.9 % | **+8.8 %** | +3.6 % | +1.3 % | +1.3 % | −1.5 % | **+1.6 %** |
| Longest time without the end of a new run, before | 8.9 s | 8.6 s | 8.6 s | 9.2 s | 9.5 s | 8.5 s | |
| The same, now | 0.4 s | 0.2 s | 0.3 s | 0.3 s | 0.2 s | 0.4 s | |
| A due retry has ended: median, longest, before | 4.6, 9.0 s | 4.3, 8.7 s | 4.5, 8.7 s | 4.7, 9.3 s | 4.7, 9.6 s | 4.3, 8.6 s | |
| The same, now | 5.2, 10.4 s | 5.2, 10.8 s | 5.0, 10.4 s | 5.4, 11.2 s | 5.2, 10.5 s | 6.3, 11.8 s | |

- **What it costs:** the last retry ends one to three seconds later, because new runs get half of the places and turns.
- **The same release differs by up to 16 % between its runs**, more than the releases do. So a difference of 1.6 % isn't proven, only that it is hardly more than 5 %. The first three pairs weren't clear
  enough (3.0 % on average), so more were added, and all are shown.
- The [first version](../reviews/phase-2c5-verification.md#findings-on-the-way) of the code needed 155.5 s, because each pass of the dispatcher looked for retries when there were none.

## Runs with several steps

3,000 runs which each have **four more steps** after their retry. There was no goal.

| | Before | Now |
| --- | --- | --- |
| A small new run, seconds | 47.91 / 89.99 / 93.76 / 94.69 | **8.37 / 11.46 / 12.16 / 12.45** |
| Again | 46.61 / 87.82 / 91.50 / 92.42 | 7.93 / 10.58 / 11.59 / 11.66 |
| Final code | | 7.31 / 9.33 / 9.89 / 9.95 |
| The last retry was executed | **21.9 and 21.3 s** | **86.1, 80.9 and 78.0 s** |
| All of these runs have ended | 94.5 s | 100.3 and 97.0 s, 3 to 6 % later |
| Transactions longer than 100 ms | 1 and 0 | 0 |

- **A new run is much better off than before, but it doesn't pass such a storm in a second.** After its retry, a run is an ordinary one, and up to 1,000 of them are active. Each step of a new run waits for one
  turn of these.
- **A single retry can come much later than before**, because the runs before it first have to end. Before, all of them were tried early and then all waited together. The runs as a whole end about as
  late as before.

## What else could have become slower

| Measurement | Goal of 2C | Now |
| --- | --- | --- |
| Looking for due steps, with 100,000 waiting: in PostgreSQL | ≤ 1 ms | **PASS**: 0.05 / 0.08 / 0.09 / 0.10 |
| 10,000 due steps are ready, in three shapes, if there are places for all | ≤ 5 s | **PASS**: 2.18, 1.50 and 1.22 s |
| The longest transaction of it | ≤ 100 ms | **PASS**, but close: 94 ms. In 2C.4 it was 41. The other 299 took at most 51. |
| Cancelling a run with 9,999 waiting steps, 5 times | ≤ 1 s | **PASS**: 297 ms at most |
| Transactions per second while nothing happens | ≤ 12 | **PASS**: 10.8 |
| Steps per second without retries, compared with before | At most 5 % fewer | **PASS**: [below](#without-retries) |

### Without retries

Steps per second with one orchestrator and four workers, in alternation. This is what everybody has today, because retries are switched off.

| Load | Rounds each | Before | Now | Difference of the medians |
| --- | --- | --- | --- | --- |
| 100 chains of 10 steps, final code | 10 | 178.9 | 185.1 | +3.4 % |
| 40 fan-outs of 25 steps, final code | 2 | 194.2 | 192.5 | −0.9 % |
| One chain of 100 steps | 4 | 35.4 | 37.0 | +4.5 % |
| One fan-out of 1,000 steps | 4 | 79.7 | 79.9 | +0.2 % |

**Before the last change it was slower:** 100 chains made 5.3 % fewer steps per second in four rounds, and 6.4 % fewer in ten. Rounds differ a lot, but PostgreSQL also needed 4 % more CPU time for each step
(4.93 instead of 4.75 ms). With the final code it needs 4.54 instead of 4.70 ms.

### Many due steps that wait for a place

100,000 due steps in parked runs beside 1,000 active runs, so that no place is free. Milliseconds, 100 times each.

| | |
| --- | --- |
| Finding the first 100 | 2.0 / 3.1 / 3.4 / 3.4 |
| Counting the places | 2.2 / 2.8 / 2.9 / 3.3 |
| Looking for due steps in active runs, at most twice a second | 13.8 / 20.3 / 20.7 / 20.9 |
| A round of the orchestrator that wakes nobody | 4.3 / 5.1 / 5.3 / 5.3 |
| A pass of the dispatcher | 2.6 / 3.4 / 3.5 / **5.8** |

### Choosing what to send

Milliseconds, with the variants that were tried:

| | Before | Retries among all ready steps | The next step decides | As built |
| --- | --- | --- | --- | --- |
| 40 runs with 1,000 ready steps each | 3.6 / 5.1 / 6.5 / 7.6 | **83.3 / 118.3 / 152.6 / 169.7** | 5.3 / 6.9 / 7.8 / 12.4 | |
| 1,000 active runs without a retry | 2.5 / 3.3 / 3.7 / 4.0 | | 3.9 / 5.2 / 5.7 / 6.9 | The query of before |
| 100 active runs without a retry, 2nd of four series | 2.2 / 3.0 / 3.4 / 3.6 | | | 2.5 / 3.5 / 4.1 / 5.7 |
| The same, 4th series | 2.2 / 3.0 / 3.3 / 3.8 | | | 2.3 / 3.0 / 3.6 / 3.8 |
