# How soon a lost attempt is noticed in a busy run, F-24

Measured on 2026-12-25 on **one machine with 4 virtual cores** (Intel Xeon, 2.1 GHz) and 16 GB. PostgreSQL 17.12 and Redis 8.12.2 run in Docker with
the settings of the tests, and share the cores with all workers. Nothing else ran meanwhile.

| Name | Code |
| --- | --- |
| **before** | `f4d3856`, the engine of milestone 2B |
| **after** | The same with the [correction of F-24](../reviews/f24-lock-starvation.md) |

Both took turns in three rounds. The same script measured both from outside, and it isn't part of either. The tables show **all losses of the three
rounds together**, and for the use of the machine the median of the three.

## In short

| Target | Result |
| --- | --- |
| P95 at most 2 seconds after the end of the lease | **PASS** in the four ordinary loads: 0.49 to 0.64 s. Before: 22 to 52 s. |
| No loss unnoticed for more than 5 seconds | **PASS** there: 0.83 s was the longest of 2,060. Before: 29 to 56 s. |
| No loss of throughput for others | **PASS**: [without losses](#ordinary-work-without-losses) and [beside a locked run](#beside-a-run-that-stays-locked) the differences are within the noise |
| Beside a run that **somebody keeps locked** | P95 2.73 s, longest 3.54 s. The first target is missed, the second is met. This load isn't part of the targets, but [it matters](#beside-a-run-that-stays-locked). |

These are measurements, not guarantees. A slower machine, more workers or an outage of the database change them.

## What is measured

- **Zero is the end of the lease.** The lease itself, 20 to 30 seconds after a real crash, comes before that. Here it lasts only 0.5 seconds, so that
  one run is enough for more than a hundred losses.
- A lost attempt is one that a worker claimed that doesn't exist. The claims use the functions of the product. That is what a worker leaves behind
  that dies after its claim.
- All times come from the clock of PostgreSQL, which notes the end of each transaction. So "saved" means that others can see it.
- **First look**: the orchestrator searches for the first time after the end of the lease. **Saved**: the attempt counts as lost, and its step may be
  executed again. **Started again**: a worker claims it. **Ended**: the step has succeeded.
- Four numbers in a cell are the **median, P95, P99 and the longest**.
- The nodes do almost nothing, so this is the highest possible pressure on the lock. Each worker has 4 places.

| Load | What it is |
| --- | --- |
| One busy run | 4,000 parallel steps, and about every 0.4 seconds a loss |
| A busy run and 12 others | 3,000 parallel steps, and 12 runs with 60 each. They lose steps in turn. |
| 32 losses at once | 3,000 parallel steps, and every 8 seconds a worker dies with 32 steps |
| 8 times as many places | 3,000 parallel steps for 8 workers with 32 places each |
| Beside a run that stays locked | The same run, and another one that somebody keeps locked for 8 of 10 seconds. That one loses steps too. Small runs arrive meanwhile. |

## From the end of the lease until the end of the repetition

In seconds.

| Load | Workers | Code | Losses | First look | Saved | Started again | Ended |
| --- | --- | --- | --- | --- | --- | --- | --- |
| One busy run | 1 | before | 358 | 0.25 / 0.48 / 0.50 / 0.51 | 38.76 / 49.40 / 51.63 / 52.58 | 38.78 / 49.42 / 51.66 / 52.60 | 38.80 / 49.44 / 51.68 / 52.63 |
| One busy run | 1 | after | 369 | 0.22 / 0.47 / 0.49 / 0.50 | **0.24 / 0.49 / 0.52 / 0.59** | 0.46 / 0.69 / 0.78 / 0.85 | 0.48 / 0.71 / 0.81 / 0.87 |
| One busy run | 2 | before | 304 | 0.27 / 0.48 / 0.51 / 0.51 | 34.96 / 43.48 / 44.66 / 45.27 | 34.98 / 43.50 / 44.68 / 45.30 | 34.99 / 43.52 / 44.70 / 45.31 |
| One busy run | 2 | after | 324 | 0.20 / 0.48 / 0.50 / 0.50 | **0.24 / 0.52 / 0.56 / 0.59** | 0.44 / 0.76 / 0.79 / 0.85 | 0.47 / 0.79 / 0.82 / 0.88 |
| One busy run | 4 | before | 310 | 0.25 / 0.48 / 0.50 / 0.51 | 37.40 / 46.58 / 48.52 / 49.26 | 37.42 / 46.60 / 48.54 / 49.28 | 37.44 / 46.62 / 48.56 / 49.29 |
| One busy run | 4 | after | 332 | 0.23 / 0.47 / 0.50 / 0.50 | **0.29 / 0.53 / 0.55 / 0.59** | 0.50 / 0.74 / 0.82 / 0.87 | 0.56 / 0.80 / 0.88 / 1.01 |
| One busy run | 8 | before | 301 | 0.25 / 0.48 / 0.50 / 0.51 | 39.09 / 51.74 / 55.25 / 56.04 | 39.10 / 51.76 / 55.27 / 56.06 | 39.12 / 51.78 / 55.28 / 56.08 |
| One busy run | 8 | after | 321 | 0.21 / 0.47 / 0.49 / 0.49 | **0.34 / 0.64 / 0.74 / 0.80** | 0.53 / 0.95 / 1.09 / 1.14 | 0.63 / 1.04 / 1.21 / 1.35 |
| A busy run and 12 others | 4 | before | 35 | 0.28 / 0.49 / 0.50 / 0.51 | 0.95 / 22.38 / 27.50 / 29.26 | 1.05 / 22.39 / 27.52 / 29.28 | 1.07 / 22.40 / 27.53 / 29.29 |
| A busy run and 12 others | 4 | after | 34 | 0.23 / 0.45 / 0.48 / 0.50 | **0.30 / 0.49 / 0.56 / 0.58** | 0.44 / 0.68 / 0.72 / 0.73 | 0.46 / 0.72 / 0.78 / 0.78 |
| 32 losses at once | 4 | before | 448 | 0.31 / 0.48 / 0.50 / 0.51 | 36.68 / 41.79 / 43.60 / 44.67 | 36.70 / 41.80 / 43.62 / 44.68 | 36.71 / 41.82 / 43.64 / 44.69 |
| 32 losses at once | 4 | after | 448 | 0.17 / 0.38 / 0.42 / 0.43 | **0.32 / 0.55 / 0.58 / 0.59** | 0.73 / 1.03 / 1.10 / 1.14 | 0.77 / 1.08 / 1.14 / 1.18 |
| 8 times as many places | 8 | before | 214 | 0.22 / 0.49 / 0.50 / 0.51 | 27.59 / 36.47 / 37.74 / 38.56 | 27.60 / 36.49 / 37.78 / 38.61 | 27.62 / 36.50 / 37.80 / 38.64 |
| 8 times as many places | 8 | after | 232 | 0.24 / 0.49 / 0.50 / 0.50 | **0.33 / 0.61 / 0.69 / 0.83** | 1.28 / 2.60 / 2.98 / 3.36 | 1.37 / 2.72 / 3.08 / 3.42 |
| Beside a run that stays locked | 4 | before | 357 | 0.24 / 0.49 / 0.51 / 0.52 | 19.98 / 31.18 / 33.25 / 34.52 | 19.99 / 31.20 / 33.27 / 34.54 | 20.00 / 31.21 / 33.30 / 34.56 |
| Beside a run that stays locked | 4 | after | 361 | 0.30 / 1.78 / 2.31 / 2.48 | **0.37 / 2.73 / 3.31 / 3.54** | 0.63 / 7.74 / 8.47 / 8.76 | 0.68 / 7.81 / 8.50 / 8.79 |

- **Before, the first look came just as early, but in vain.** The time until "saved" is the time until the run was free by chance.
- Most of what remains is the pause of the orchestrator, `ENGINE_POLL_SECONDS`, which is 0.5 s. The wait for the lock adds between 5 and 416 ms.
- From "saved" to "started again" takes longer now, because the step takes its place behind others that are ready: 0.1 to 0.4 s in the median, and 0.9
  s with 8 times as many places, where more wait ahead. Before, there were hardly any others left when it was noticed.

**Fairness.** In the second load, losses of the 12 smaller runs took 0.35, 0.63, 0.89 and 0.95 s before and 0.26, 0.45, 0.47 and 0.47 s after. Those
of the large one took 9.04, 24.09, 28.23 and 29.26 s before, and 0.31, 0.53, 0.57 and 0.58 s after. So the size of a run hardly matters any more.
These are only 13 to 21 losses for each group.

## In PostgreSQL

In milliseconds. "Before" never waited for a lock.

| Load | Workers | Code | Wait for the lock | Lock held | Transaction | Search | Waits given up |
| --- | --- | --- | --- | --- | --- | --- | --- |
| One busy run | 1 | before | – | 7 / 27 / 33 / 110 | 8 / 28 / 35 / 112 | 1.3 / 2.6 / 3.7 / 4.6 | 0 |
| One busy run | 1 | after | 5 / 27 / 102 / 160 | 10 / 14 / 31 / 37 | 20 / 42 / 114 / 173 | 1.3 / 3.4 / 5.5 / 10.8 | 0 |
| One busy run | 2 | before | – | 6 / 9 / 32 / 36 | 8 / 12 / 34 / 38 | 1.3 / 3.2 / 3.9 / 7.0 | 0 |
| One busy run | 2 | after | 19 / 49 / 76 / 134 | 10 / 31 / 38 / 120 | 35 / 75 / 116 / 150 | 1.4 / 3.1 / 6.0 / 20.2 | 0 |
| One busy run | 4 | before | – | 7 / 10 / 36 / 40 | 8 / 11 / 39 / 41 | 1.4 / 3.0 / 4.3 / 10.3 | 0 |
| One busy run | 4 | after | 39 / 88 / 114 / 213 | 10 / 30 / 38 / 42 | 54 / 111 / 138 / 230 | 1.4 / 3.1 / 5.7 / 9.8 | 0 |
| One busy run | 8 | before | – | 6 / 8 / 34 / 40 | 8 / 10 / 35 / 42 | 1.4 / 3.1 / 5.3 / 11.3 | 0 |
| One busy run | 8 | after | 80 / 257 / 373 / 416 | 12 / 34 / 98 / 110 | 99 / 286 / 405 / 445 | 1.5 / 3.4 / 5.2 / 9.8 | 0 |
| A busy run and 12 others | 4 | before | – | 17 / 68 / 89 / 98 | 20 / 70 / 93 / 102 | 1.5 / 3.8 / 6.8 / 8.9 | 0 |
| A busy run and 12 others | 4 | after | 8 / 68 / 86 / 88 | 25 / 66 / 95 / 108 | 43 / 115 / 127 / 133 | 1.7 / 4.7 / 9.0 / 13.0 | 0 |
| 32 losses at once | 4 | before | – | 6 / 9 / 32 / 99 | 8 / 11 / 35 / 101 | 1.5 / 3.2 / 4.6 / 7.4 | 0 |
| 32 losses at once | 4 | after | 40 / 65 / 65 / 65 | 100 / 163 / 163 / 163 | 146 / 201 / 201 / 201 | 1.6 / 3.6 / 8.0 / 11.9 | 0 |
| 8 times as many places | 8 | before | – | 6 / 9 / 68 / 76 | 8 / 11 / 71 / 77 | 1.4 / 3.3 / 4.7 / 8.3 | 0 |
| 8 times as many places | 8 | after | 71 / 202 / 320 / 345 | 12 / 30 / 68 / 87 | 90 / 234 / 363 / 376 | 1.3 / 3.4 / 7.5 / 12.4 | 0 |
| Beside a run that stays locked | 4 | before | – | 6 / 13 / 28 / 88 | 8 / 17 / 35 / 89 | 1.8 / 4.8 / 6.6 / 17.0 | 0 |
| Beside a run that stays locked | 4 | after | 18 / 78 / 101 / 149 | 12 / 33 / 35 / 60 | 39 / 95 / 120 / 166 | 1.5 / 3.8 / 6.0 / 12.4 | 6 |

- **The wait grows with the number of those who queue**, not with the size of the run. There is one for each worker, since a worker claims one step at
  a time, and one for each result that is saved.
- With 32 losses at once, one transaction ends them all, so it holds the lock longer. In other runs nobody notices.
- **The most that one transaction does is 100 losses.** With the lock on a run of 4,000 steps, five measurements each: 5 ms for one loss, 24 for 10,
  76 for 32 and 250 for 100, 287 at most.

## Use of the machine

| Load | Workers | Code | Steps/s | Places in use | Cores: workers | Orchestrator | PostgreSQL | Machine busy |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| One busy run | 1 | before | 51 | 25% | 0.53 | 0.07 | 0.28 | 30% |
| One busy run | 1 | after | 74 | 36% | 0.74 | 0.10 | 0.38 | 41% |
| One busy run | 2 | before | 59 | 21% | 0.62 | 0.07 | 0.31 | 33% |
| One busy run | 2 | after | 81 | 31% | 0.88 | 0.10 | 0.42 | 45% |
| One busy run | 4 | before | 52 | 17% | 0.67 | 0.07 | 0.32 | 34% |
| One busy run | 4 | after | 77 | 25% | 0.96 | 0.10 | 0.44 | 48% |
| One busy run | 8 | before | 53 | 14% | 0.70 | 0.07 | 0.34 | 35% |
| One busy run | 8 | after | 71 | 22% | 0.98 | 0.10 | 0.45 | 48% |
| A busy run and 12 others | 4 | before | 94 | 26% | 1.09 | 0.10 | 0.49 | 52% |
| A busy run and 12 others | 4 | after | 101 | 26% | 1.14 | 0.10 | 0.51 | 54% |
| 32 losses at once | 4 | before | 42 | 12% | 0.50 | 0.07 | 0.25 | 27% |
| 32 losses at once | 4 | after | 90 | 26% | 1.00 | 0.09 | 0.46 | 42% |
| 8 times as many places | 8 | before | 53 | 2% | 0.70 | 0.04 | 0.33 | 34% |
| 8 times as many places | 8 | after | 73 | 3% | 0.99 | 0.07 | 0.45 | 46% |
| Beside a run that stays locked | 4 | before | 43 | 12% | 0.59 | 0.10 | 0.31 | 33% |
| Beside a run that stays locked | 4 | after | 55 | 17% | 0.76 | 0.12 | 0.39 | 41% |

| Load | Workers | Code | Connections | Of the orchestrator | Waiting for a lock | MiB for each worker | Orchestrator |
| --- | --- | --- | --- | --- | --- | --- | --- |
| One busy run | 1 | before | 8 | 2 | 0.3 | 95 | 95 |
| One busy run | 1 | after | 9 | 3 | 0.4 | 96 | 95 |
| One busy run | 2 | before | 12 | 2 | 1.5 | 96 | 95 |
| One busy run | 2 | after | 13 | 3 | 2.4 | 97 | 96 |
| One busy run | 4 | before | 21 | 2 | 3.9 | 96 | 96 |
| One busy run | 4 | after | 21 | 3 | 6.0 | 96 | 96 |
| One busy run | 8 | before | 39 | 2 | 8.2 | 96 | 95 |
| One busy run | 8 | after | 39 | 3 | 12.5 | 96 | 97 |
| A busy run and 12 others | 4 | before | 20 | 2 | 5.2 | 93 | 93 |
| A busy run and 12 others | 4 | after | 22 | 3 | 5.4 | 93 | 92 |
| 32 losses at once | 4 | before | 21 | 2 | 2.7 | 92 | 92 |
| 32 losses at once | 4 | after | 21 | 3 | 5.1 | 92 | 93 |
| 8 times as many places | 8 | before | 45 | 2 | 8.1 | 92 | 92 |
| 8 times as many places | 8 | after | 46 | 3 | 12.6 | 92 | 92 |
| Beside a run that stays locked | 4 | before | 20 | 2 | 4.1 | 92 | 93 |
| Beside a run that stays locked | 4 | after | 21 | 3 | 6.0 | 92 | 93 |

"Before" is slower here because the last part of these runs consisted of waiting. Its throughput isn't a measure for ordinary work. That comes next.

## Ordinary work, without losses

Four rounds, both in turns, with `scaling.py` of milestone 2B. Steps per second: the median, and all four measurements.

| Load | Workers | Before | After | Difference |
| --- | --- | --- | --- | --- |
| One run with 1,000 parallel steps | 1 | 104 (84, 103, 105, 108) | 101 (94, 98, 103, 109) | −4 % |
| | 4 | 110 (93, 105, 115, 124) | 116 (107, 111, 120, 123) | +5 % |
| 40 runs with 25 parallel steps | 1 | 114 (98, 111, 118, 119) | 115 (111, 112, 119, 123) | +1 % |
| | 4 | 242 (231, 234, 249, 252) | 236 (227, 235, 237, 245) | −2 % |

The same code differed by up to 34 % between two rounds. **So these differences are noise**, and nothing shows that ordinary work became slower. When
there are no losses, the only addition is a search twice a second, and that existed before.

## Beside a run that stays locked

Somebody holds a lock and stands still, for example a frozen process. PostgreSQL ends the transaction of a frozen FlowForge process after 10 seconds,
but not that of a person with another program. Two questions matter:

**Do others wait?** New small runs started after 264, 489, 511 and 516 ms before, and after 261, 491, 510 and 516 ms with the correction. **No.** That
is why recovery has a loop of its own. When it shared the loop, they waited up to 5 seconds: see the
[comparison](../reviews/f24-lock-starvation.md#strategies).

**Do other losses wait?** Yes, for a limited time. The locked run has a loss too, so the orchestrator queues for it, for 1 second at first and later
for 2.5. A loss of another run that comes in this time waits. In each round it gave up 6 waits, and 39 of 361 losses took longer than 2 seconds. The
longest took 3.54 s. A shorter limit would help here, but with many workers it would give up in ordinary queues, and those took up to 416 ms.
Recovering several runs at once would help too, and would need more connections. Neither seems worth it for such a rare case.

**After a loss was saved, up to 8.5 seconds passed until its step started again**, and up to 8.4 before the correction. That has another reason, which
already existed: a worker that receives a step of the locked run waits for its lock, and its other messages wait with it. See [technical
debt](../TECHNICAL_DEBT.md#planned-improvements).

## Measure again

The [losses](f24-recovery.jsonl) and the [ordinary work](f24-throughput.jsonl) contain every single measurement.

```bash
uv run python tests/benchmarks/recovery.py --table docs/benchmarks/f24-recovery.jsonl
```

```bash
uv run python tests/benchmarks/scaling.py --table docs/benchmarks/f24-throughput.jsonl
```

```bash
uv run python tests/benchmarks/recovery.py "one busy run" 4 > results.jsonl
```

To measure another release, start the same file in the folder of that release.
