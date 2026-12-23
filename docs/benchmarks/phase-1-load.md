# The engine under load, end of Phase 1

Measured on 2026-12-23 for the [final audit](../reviews/phase-1-final-audit.md), on the machine of the
[benchmark of single runs](phase-1c-engine.md): 4 virtual cores, PostgreSQL 17.12 in Docker with default settings. The
engine is a process of its own and is only watched from outside. Each line is **one** measurement, so read differences
below 20 % as noise. Nothing here is a comparison with another product.

```bash
uv run python tests/benchmarks/load.py mixed cancel
```

## Many runs at once

1,000 steps in total. Places are `ENGINE_CONCURRENCY`. A step is measured from its claim to its saved result.

| Runs × steps | Places | Seconds | Steps per second | Step ms, median / p95 / p99 | CPU | Memory MiB | Connections: most open, average in use, average waiting for a lock |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 × 1,000 | 4 | 21.3 | 47 | 19 / 25 / 31 | 74 % | 74 | 4, 1.3, 0.04 |
| 20 × 50 | 4 | 14.9 | 67 | 20 / 25 / 30 | 89 % | 69 | 5, 1.8, 0.00 |
| 20 × 50 | 16 | 16.5 | 61 | 22 / 29 / 38 | 87 % | 69 | 5, 1.8, 0.00 |
| 20 × 50 | 64 | 14.9 | 67 | 21 / 25 / 28 | 89 % | 69 | 4, 1.8, 0.00 |

- **More places don't help.** Steps with the built-in nodes end sooner than the next one can be claimed, and the
  process needs nearly a whole core. Python executes one thing at a time.
- **Locks aren't the problem** with one process, and four or five connections are enough.

## Several engine processes

Not supported before Phase 2. This only shows what separate workers could bring. PostgreSQL shares the four cores.

| Processes | 40 runs × 50 steps | 1 run × 2,000 steps |
| --- | --- | --- |
| 1 | 65 steps per second | 46 |
| 2 | 115 | 46 |
| 4 | 149 | 44 |

**Many runs become faster, one large run doesn't.** Its results take turns, because each one locks the run. This is the
most important number for [Phase 2](../architecture/phase-2-readiness.md).

## Fairness

Twelve runs with 5 steps, one every 0.4 seconds. From creating a run to its end:

| Beside it | Median / p95 / p99 |
| --- | --- |
| Nothing | 739 / 1,072 / 1,195 ms |
| A chain of 3,000 steps | 429 / 734 / 758 ms |
| A fan-out of 3,000 steps | 494 / 730 / 753 ms |

A large run doesn't delay small ones. They are even quicker, because a busy engine doesn't pause between its questions.

## Cancelling

| Steps of the run | Three first requests | The same request again, 50 at once |
| --- | --- | --- |
| 100 | 26, 32, 39 ms | 0.6 s for all |
| 1,000 | 38, 46, 63 ms | 0.9 s for all |
| 10,000 | 248, 261, 339 ms | 4.3 s for all |

Repeated requests all got 200 and take turns on the lock.

## Restarts

A chain of 200 steps, and five times `SIGKILL` and a new process, with a lease of 2 seconds. The next result was there
after 0.7, 0.6, 0.8, 2.7 and 2.6 seconds. The longer ones had to wait for the lease of an interrupted step. Two
attempts were lost, and each of the 200 steps succeeded exactly once.

## Large data

Four runs at once:

| Each step passes on | Step ms, median / p95 / p99 | Memory MiB |
| --- | --- | --- |
| 10 bytes, chain of 20 | 23 / 28 / 35 | 67 |
| 1,000,000 bytes, chain of 20 | 263 / 325 / 338 | 80 |
| 100,000 bytes, ten paths into one merge | 40 / 181 / 198 | 76 |

## Doing nothing

6.5 transactions per second, 1.7 % of a core and 65 MiB.

## What Phase 2 should address

1. **One process executes at most about 65 steps per second.** Separate workers, not more places in one.
2. **One large run is limited to about 46 steps per second by its lock.** More workers don't change that. Shorter
   transactions, or saving several results at once, would. It needs a decision, because a crash would then repeat more.
3. **About 16 statements for each step.** Some could be combined into one without weakening anything.
4. **Up to a second of waiting when nothing else is happening.** Redis delivery removes most of it.
