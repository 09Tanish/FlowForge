# Capacity

**Belongs to [decision 0013](../decisions/0013-observability-and-reliability.md), accepted on 2026-12-27.** All profiles are **provisional** until 2D.4 has tried them. Measured values come from **one machine with four cores**, on which everything runs: [measurements](../benchmarks/phase-2d-baseline.md). What is calculated
for several machines says so. It was never measured.

## What limits first

| Situation | First limit | More workers? |
| --- | --- | --- |
| Many runs, short steps, one machine | **Processor.** One worker fills one core, and four workers with PostgreSQL fill nearly all four. | Help up to 4, then nothing, with 8 slightly worse |
| Many runs, steps that **wait** (a service answers in 100 ms or more) | **Places**: workers × 4 | **Help, nearly in proportion** |
| **One large run** | **The lock on that run**: about 7 ms for each step with 4 workers, 10 with one, since they [claim several together](task-claiming.md#several-steps-of-one-run) | Help a little: 96 steps/s with one, [143 with 4](../benchmarks/phase-2d3.md). More weren't measured. |
| Many workers on several machines | **Connections of PostgreSQL**: 11 workers | Not possible without raising the limit |
| Everything else | Redis is far from any limit | – |

## The settings of today

| Setting | Value | What it limits |
| --- | --- | --- |
| `max_connections` of PostgreSQL | 100, of which 3 are reserved for administrators | **97 for all** |
| `API_DATABASE_POOL_SIZE` | 15 for each API process | Requests that use the database at once. Others wait up to 15 s. |
| Orchestrator | 3 + 1 for the leadership | 4, also for one that stands by |
| `ENGINE_DATABASE_POOL_SIZE` | 7 for each worker | Has to be places + 3 |
| `ENGINE_CONCURRENCY` | 4 | Steps at once in a worker |
| `ENGINE_MAX_ACTIVE_RUNS` | 1,000 | Runs that have started. Others wait. |
| `ENGINE_DISPATCH_BACKLOG` | 20 | Steps in Redis that wait for a place |
| Connections of Redis | At most 10 for each API, 11 for each engine process | Redis allows 10,000 |
| Pending runs | **No limit** | Only the disk |

## Connections

```text
API × 15  +  orchestrators × 4  +  workers × (places + 3)  ≤  max_connections − 3 − reserve
```

The active orchestrator compares this with the registered workers, and logs `connections_short` once when the server allows too few. It changes nothing by itself.

A reserve of 10 is recommended, for a migration, a backup, `psql` and monitoring.

| API processes | Orchestrators | Taken before the first worker | Workers with 4 places, **with reserve** | Without reserve |
| --- | --- | --- | --- | --- |
| 1 | 1 | 19 | **9** | 11 |
| 1 | 2 | 23 | **9** | 10 |
| 2 | 2 | 38 | **7** | 8 |
| 3 | 2 | 53 | **4** | 6 |

- These are the largest numbers that can happen. In practice far fewer are open: [measured](../benchmarks/phase-2d-baseline.md#processes) were at most 7 for two busy workers together, instead of 14. **Don't plan with that**: in an outage, all of them are wanted at once.
- **More places need fewer connections for each place.** Within 97 connections: 11 workers with 4 places are 44 places, 7 with 8 are 56, 4 with 16 are 64. That only helps for steps that wait, because one worker has one core.
- **Too many workers lose nothing, but slow down.** [Measured](../benchmarks/phase-2d-baseline.md#too-many-workers-for-the-connections) with 25 connections for a need of 60: many refusals in the logs, every run ended. For longer and larger loads that isn't known yet.
- **Above that:** raise `max_connections`. Every connection costs PostgreSQL memory, so 200 are reasonable, 1,000 aren't. A pool in front of PostgreSQL (PgBouncer) in the mode *transaction* doesn't fit the leadership, which needs a connection of its own. Not before a measurement asks for it.

## Processor

Processor time for each step with very short handlers, median of several rounds:

| | 1 worker | 4 workers |
| --- | --- | --- |
| Workers | 9.8 ms | 10.9 ms |
| Orchestrator | 1.4 ms | 1.3 ms |
| PostgreSQL | 4.9 ms | 5.0 ms |
| Redis | 0.4 ms | 0.3 ms |
| **Together** | **16.5 ms** | **17.5 ms** |

From this follow, as calculations:

- **One worker: at most 1,000 / 9.8 = 102 steps per second.** Measured: 104, with 1.02 cores in use. So one worker is limited by Python's one core, and more places don't change it.
- **Four cores: at most 4,000 / 17.5 = 229 steps per second.** Measured: 198 with 4 workers. The rest goes to the test itself and to switching between processes.
- **Several machines (calculated, not measured):** PostgreSQL needs 5 ms for each step, so 200 steps per second for each of its cores, as long as they belong to different runs. The connections allow 9 workers, which is about 900 steps per second and would need 4 to 5 cores for PostgreSQL alone. **Whether locks, disk or the
  network limit earlier is unknown.**

### How many workers for a load

```text
workers  =  the larger of
              steps per second × 0.011                          (processor)
              steps per second × (duration of the handler + 0.03) / places   (waiting)
```

Then add 30 %, and one more worker so that one may fail. Example: 50 steps per second that wait for one second each: processor 0.6, waiting 50 × 1.03 / 4 = 13. That is more than the connections allow. **So this work needs 16 places for each worker**: 50 × 1.03 / 16 = 3.2, with the additions 6 workers with 19 connections each. Together with API and orchestrator that is 133, so
`max_connections` has to be raised to 150. **More than 4 places were never measured under load**: 2D.4.

## One large run

Its steps change the same row, one after the other. [Measured](../benchmarks/phase-2d-baseline.md#one-large-run): each step holds the lock twice, 10.6 ms together with one worker and 13.8 ms with eight. That allows 94 and 72 steps per second, and 69 to 85 were reached.

- A run of 1,000 steps takes at least 11 seconds, one of 10,000 about two minutes, **with any number of workers**.
- Advice until this changes: divide very large work into several runs.
- What could change it is in the [analysis](phase-2d-readiness.md#a-and-b-one-large-run).

## Waiting work

- **Pending runs are only rows.** 5,000 of them cost nothing but the disk. The waiting time is their number divided by the runs that end in a second.
- `ENGINE_MAX_ACTIVE_RUNS` protects memory and fairness. A worker remembers at most 50,000 steps. 1,000 active runs with more than 50 steps each exceed that, and then states have to be loaded again, which costs [10 to 13 ms for a run of 1,000 steps](../benchmarks/phase-2d-baseline.md#one-large-run).
- **The queue in Redis stays small by design**, and needs no planning.

**Supported load** is a load at which the waiting work returns to 0 again and again. Proposed limit: **70 % of the measured throughput**, so 140 steps per second on a machine like this one with four workers.

## Storage

[Measured](../benchmarks/phase-2d-baseline.md#storage) with small data: **about 1.3 KB for each step** with its attempt, events, output and indexes. To that, twice the size of large inputs and outputs has to be added, because one step's output is stored once and the input of a run once.

| Steps in a day | In a day | In a year, **because nothing is deleted** |
| --- | --- | --- |
| 10,000 | 13 MB | 5 GB |
| 100,000 | 130 MB | 48 GB |
| 1,000,000 | 1.3 GB | 480 GB |

- The write-ahead log and a backup need space too: at least the size of the database again.
- Without a [rule for deleting](../TECHNICAL_DEBT.md#retention-sensitive-data-and-credentials), the disk decides. That is a reason to settle it before 100,000 steps a day.
- Redis: a few megabytes. Its file is rewritten by itself.
- Metrics, if Prometheus is used: at most 1.7 GB for 15 days in development.

## Memory

| Process | Without work | Busy | Plan with |
| --- | --- | --- | --- |
| Orchestrator | 76 MiB | up to 128 MiB ([2B](../benchmarks/phase-2b.md)) | 256 MiB |
| Worker | 75 MiB | 79 MiB with small data. Data of 1 MiB in each place and full caches need more. | 512 MiB |
| API | – | 76 MiB more for recovering 10,000 steps ([2C.4](../benchmarks/phase-2c4.md)) | 512 MiB |
| PostgreSQL | 40 MiB | 48 MiB with a small database | 1 GiB, more with a large one |
| Redis | 4 MiB | – | 128 MiB |

## Profiles

**Provisional.** Development is what was measured. The others are calculated from it, and have to be tried in 2D.4 before anybody relies on them.

| | Development | Small deployment | Larger deployment |
| --- | --- | --- | --- |
| Machines | 1 with 4 cores, 8 GB | 1 with 8 cores, 16 GB | 3: PostgreSQL alone with 8 cores and 32 GB, two with 8 cores for the rest |
| API | 1 | 1 | 2 |
| Orchestrator | 1 | 2, one stands by | 2, on different machines |
| Workers × places | 2 × 4 | 4 × 4 | 7 × 4 |
| `max_connections` | 100 | 100 | 100. 200 for more workers. |
| Connections at most | 33 | 51 | 87 |
| Active runs | 1,000 | 1,000 | 1,000 |
| Short steps per second, supported | about 100 | about 200 (calculated) | about 450 (calculated) |
| Evidence | **Measured** | NOT RUN | NOT RUN |

**A deployment isn't possible yet in any case**: there is no sign-in, and other conditions are [open](../TECHNICAL_DEBT.md#what-has-to-be-done-when).

## When more workers help

```mermaid
flowchart TD
    A{Do ready steps wait<br/>although all places are used?} -->|No| B[More workers change nothing]
    A -->|Yes| C{Do the steps wait<br/>for other services?}
    C -->|Yes| D[More places, then more workers]
    C -->|No| E{Do they belong<br/>to one run?}
    E -->|Yes| F[More workers make it slower.<br/>Divide the run.]
    E -->|No| G{Is a core free?}
    G -->|Yes| H[More workers]
    G -->|No| I[Another machine]
    D --> J{Connections above 80 %?}
    H --> J
    I --> J
    J -->|Yes| K[Raise max_connections first]
```
