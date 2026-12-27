# Phase 2D: measurements before anything is built, and how to measure

**Newly measured on 2026-12-27, unless a line says otherwise.** The first part is evidence, the [second](#the-method) is the design for the benchmarks of 2D. What follows from the numbers is in the [assessment](../architecture/phase-2d-readiness.md).

## Conditions

| | |
| --- | --- |
| Code | `main` at `1e53e2a`, in a throwaway copy outside the repository. **Trials changed only that copy.** Nothing of it is in a pull request. |
| Machine | Virtual, 4 cores, 15 GiB. It isn't ours alone: rounds differ. |
| Software | Python 3.13, PostgreSQL 17.12, Redis 8.12.2, `prometheus-client` 0.27.0, `opentelemetry-sdk` 1.46.2 |
| Setup | Everything on this machine: test, API, orchestrator, workers, PostgreSQL, Redis. Disposable, removed afterwards. Handlers do nothing, so **only FlowForge itself is measured.** |
| Order | Variants in turn within each round |

The numbers are lower than [in 2B](phase-2b.md): one large run reached 118 steps per second then and 81 to 94 today. The machine is slower today. 2B's code wasn't measured again beside it, so **a small loss by 2C can't be excluded**. 2C.5 compared
itself with 2B on the same day and [found none](phase-2c5.md). Never compare numbers of different days.

## What a measurement costs

One call, median of 15 rounds, nothing else running:

| | Microseconds | Memory of the import |
| --- | --- | --- |
| Own counter in Python, as today | 0.12 | – |
| Reading the clock | 0.06 | – |
| Prometheus: counter, histogram | 0.23, 0.55 | 9.4 MiB |
| The same, looking up the labels each time | 1.23, 1.03 | |
| OpenTelemetry: counter, histogram | 5.39, 5.49 | 12.0 MiB |
| OpenTelemetry: recorded span, not sampled span | 43.07, 5.90 | 16.7 MiB |
| A log entry as JSON, one below the level | 10.26, 0.11 | – |

Answering `/metrics`. Nothing else happens in the process during that time:

| Series | Median | Longest | Size | Memory |
| --- | --- | --- | --- | --- |
| 200 | 0.8 ms | 0.9 ms | 3 KiB | 0.2 MiB |
| 1,000 | 3.9 ms | 5.5 ms | 17 KiB | 0.8 MiB |
| 5,000 | 20.2 ms | 22.8 ms | 91 KiB | 4.1 MiB |
| 20,000 | 84.5 ms | 101.2 ms | 392 KiB | 16.5 MiB |

### In the real engine

A trial measured every operation, transaction, statement, lock, and pause of the garbage collection, and was asked for its numbers every 5 seconds. *Traces* did that **and** recorded five spans for each step, which were encoded and thrown away. Six rounds, median of the differences within a round, 95 % interval by resampling:

| Work | Variant | Without | With | Difference | Interval |
| --- | --- | --- | --- | --- | --- |
| 40 runs with 25 parallel steps, 1 worker | Metrics | 104 | 101 | **−4.2 %** | −5.0 to −1.7 % |
| 40 runs with 25 parallel steps, 1 worker | Metrics and traces | 104 | 93 | **−10.8 %** | −13.6 to −9.6 % |
| 40 runs with 25 parallel steps, 4 workers | Metrics | 198 | 197 | **−0.6 %** | −2.3 to +0.6 % |
| 40 runs with 25 parallel steps, 4 workers | Metrics and traces | 198 | 187 | **−8.4 %** | −10.3 to −4.4 % |
| One run with 1,000 parallel steps, 1 worker | Metrics | 93 | 89 | **−3.7 %** | −6.4 to +0.8 % |
| One run with 1,000 parallel steps, 1 worker | Metrics and traces | 93 | 85 | **−7.6 %** | −11.2 to −6.3 % |

- **Prometheus metrics cost between 0.6 and 4.2 %** in the middle. That fits the goal of 5 %. For one large run the interval reaches 6.4 %, so there the goal **isn't proven yet**. The trial measured more than the [catalogue](../architecture/metrics-catalogue.md) needs: every single statement, and it looked up all labels each time.
- **Traces cost 8 to 11 %.** That is above the goal, if every step is recorded.

## Throughput

Three rounds, median. Steps per second:

| Work | 1 worker | 2 | 4 | 8 |
| --- | --- | --- | --- | --- |
| 40 runs with 25 parallel steps | 99 | 165 | 199 | 192 |
| 100 chains of 10 | 96 | – | 176 | – |
| **One run with 1,000 parallel steps** | 91 | 94 | 82 | 79 |
| One chain of 100 | 43 | – | – | – |
| 40 chains of 10, each step waits 100 ms | 34 | 67 | 116 | 128 |

- The lowest and highest rounds differ by up to 23 %.
- **Four workers are the best on four cores** for many runs. Steps that wait gain a little from eight. One large run gains nothing from any number.
- Two workers bring 1.7 times the throughput of one, four bring 2.0 times. With steps of 100 ms it is 2.0 and 3.4 times.

What the machine does meanwhile, for 40 runs of 25 steps:

| Workers | Cores: workers | Orchestrator | PostgreSQL | Redis | Statements for each step | Connections at most, with the test's own | Step: median, P95, P99 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | 1.01 | 0.14 | 0.52 | 0.04 | 17.3 | 9 | 13, 16, 17 ms |
| 2 | 1.66 | 0.25 | 0.83 | 0.05 | 17.4 | 12 | 15, 20, 32 ms |
| 4 | 2.15 | 0.25 | 1.01 | 0.05 | 16.8 | 20 | 24, 35, 50 ms |
| 8 | 2.37 | 0.21 | 1.03 | 0.05 | 16.8 | 36 | 44, 72, 135 ms |

### One large run

1,000 parallel steps in one run:

| Workers | Steps per second | Waiting for the lock, each step | Step: median, P95, P99 |
| --- | --- | --- | --- |
| 1 | 91 | 3 ms | 16, 18, 20 ms |
| 2 | 94 | 23 ms | 26, 38, 44 ms |
| 4 | 82 | 69 ms | 45, 92, 133 ms |
| 8 | 79 | 144 ms | 64, 214, 331 ms |

Where the time goes, from `profiling.py`. One measurement for each number of workers, and the profiler itself makes everything slower. Milliseconds for each step:

| | 1 worker | 2 | 4 | 8 |
| --- | --- | --- | --- | --- |
| Steps per second | 81 | 85 | 80 | 69 |
| **Lock held**, claim + result | 4.7 + 5.9 | 5.2 + 6.2 | 5.9 + 6.0 | 7.0 + 6.8 |
| Steps per second that this allows | 94 | 88 | 84 | 72 |
| Statement that waits for the lock, claim + result | 2.5 + 4.5 | 13.6 + 16.3 | 39.4 + 37.4 | 97.0 + 83.3 |
| Catching up on the state, twice | 2.7 to 3.3 in all four | | | |
| Decisions of the core | 0.1 to 0.3 in all four | | | |
| Loading inputs | 5.4 to 7.2 in all four | | | |
| Loading a state completely | 0.00 to 0.01 times for each step, 10 to 13 ms each | | | |

**While the lock is held, the statements themselves execute for only about 1 ms** (next table: 0.36 + 0.40 + 2 × 0.07 ms). The other nine tenths are everything around them: Python, the way between the processes, planning and protocol in PostgreSQL, waiting for a core, and the commit. How they divide wasn't measured.

The commit is only a small part of it: without waiting for the disk (`synchronous_commit = off`), three rounds gave 94, 80 and 96 steps per second instead of 84, 80 and 85. **Only a diagnosis.** It risks losing accepted results and isn't proposed.

## Which queries are expensive

`pg_stat_statements` with 4 workers and 1,000 steps. Milliseconds, only the most expensive:

| Query | One run of 1,000: calls, mean, longest | 100 chains of 10: calls, mean, longest |
| --- | --- | --- |
| Claim: marks the run and **waits for its lock** | 1,000, **33.5**, 183.6 | 1,000, 0.26, 4.1 |
| Result: **waits for the lock** | 1,000, **31.2**, 171.2 | 1,000, 0.05, 1.7 |
| Saves a claim: step, attempt, event | 1,000, 0.36, 2.0 | 1,000, 0.47, 3.6 |
| Saves a result: step, attempt, output, event | 998, 0.40, 1.7 | 900, 0.58, 3.7 |
| Sizes of the inputs | 999, 0.15, 0.5 | 900, 0.08, 2.0 |
| Events since the last look | 1,996, 0.07, 0.6 | 1,616, 0.06, 2.3 |
| Search of the dispatcher | 273, 0.19, 2.5 | 431, 0.55, 3.2 |

**No query is slow by itself.** The only expensive ones wait for the lock. The write-ahead log grows by 3.5 to 3.9 KB for each step.

## One locked run beside small ones

Two workers, 60 small runs with 4 steps each that arrive one after the other, and a run of 200 steps that a connection locks for 8 out of 10 seconds. Median of three rounds. From ready to claimed, in milliseconds:

| | Median | P95 | P99 | Longest | Steps above 1 s, of 300 |
| --- | --- | --- | --- | --- | --- |
| No run is locked | 10 | 117 | 197 | 261 | 0, 0, 0 |
| **Locked, as today** | 188 | 5,577 | 7,660 | 8,177 | 49, 51, 49 |
| Locked, next message after 250 ms | 216 | 5,532 | 7,647 | 8,234 | 49, 50, 50 |
| Locked, all at once | 158 | 5,485 | 7,593 | 8,226 | 49, 49, 50 |
| Locked, as today, measured again | 187 | 5,556 | 7,638 | 8,179 | 49, 49, 49 |
| **Locked, leave and limit**, first version | 243 | 2,175 | 3,688 | 4,221 | 65, 45, 65 |
| **Locked, leave and limit**, second version | 377 | 5,425 | 5,487 | 19,611 | 60, 131, 54 |

- *Next message after 250 ms*: a worker stops waiting for the locked run and goes on. *All at once*: each received message is claimed by itself. **Neither helps**, probably because the steps of the locked run soon fill all workers and the room in Redis.
- *Leave and limit*: a worker waits for 500 ms, then leaves the steps of this run alone for 2 seconds, **and** one run gets at most half of the room in Redis.
  - **First version:** the longest delay is halved, but more steps than before wait for longer than 1 second.
  - **Second version:** longest delays of 2.6, 5.5 and **19.6 seconds** in the three rounds. **Worse than today in one of them.** Why wasn't investigated.

What *leave and limit* costs if no run is locked, median of the differences within a round:

| Work | Variant | Today | With | Difference | Interval |
| --- | --- | --- | --- | --- | --- |
| 40 runs with 25 parallel steps, 4 workers | First version | 194 | 195 | **−0.3 %** | −8.5 to +8.7 % |
| One run with 1,000 parallel steps, 4 workers | First version | 88 | 20 | **−77.6 %** | −78.5 to −75.6 % |
| One run with 1,000 parallel steps, 8 workers | First version | 77 | 19 | **−74.6 %** | −77.1 to −72.4 % |
| 40 runs with 25 parallel steps, 4 workers | Second version | 179 | 175 | **−4.1 %** | −5.4 to +0.5 % |
| One run with 1,000 parallel steps, 4 workers | Second version | 80 | 73 | **−5.1 %** | −13.9 to +2.5 % |
| One run with 1,000 parallel steps, 8 workers | Second version | 69 | 72 | **+0.2 %** | −7.3 to +4.7 % |

The first version made one large run **four times slower**. The reason is known: workers call the dispatcher when exactly 10 messages are left, which is half of the room, and one run alone never had more than 10. So only the pause of 0.5 seconds refilled the queue. The second version
calls at 5, and a loss isn't provable any more.

**Conclusion: the reason is only partly understood, and a correction isn't found.** That the room in Redis matters is supported by the first version, but wasn't measured directly. Three rounds are few, but enough to refuse all of these variants.

## The API

The real process with one connection to it for each simultaneous request, on the same machine. Milliseconds. *Beside work*: two workers execute 8 runs of 1,000 steps.

| Request | At once | Alone: median, P95, P99 | Beside work: median, P95, P99 |
| --- | --- | --- | --- |
| Read a run of 10 steps | 1 | 6, 7, 9 | 8, 11, 14 |
| Read a run of 10 steps | 10 | 25, 52, 77 | 35, 58, 76 |
| Read a run of 10 steps | 50 | 136, 221, 245 | 150, 245, 318 |
| Create a run of 10 steps | 1 | 18, 22, 24 | 25, 31, 39 |
| Create a run of 10 steps | 10 | 90, 160, 171 | 101, 120, 127 |
| Create a run of 10 steps | 50 | 468, 833, 1,335 | 498, 874, 1,027 |
| `GET /operations` | 1 | 6, 13, 20 | 12, 17, 20 |
| List of runs | 1 | 10, 12, 14 | 11, 16, 19 |
| Read a run of 10,000 steps | 1 | 8, 9, 9 | 12, 16, 16 |
| Its first 100 steps | 1 | 42, 49, 55 | 62, 80, 84 |
| Read a workflow of 10,000 steps | 1 | 286, 332, 332 | 272, 371, 371 |
| Create a run of 10,000 steps | 1 | 603, 697, 697 | NOT RUN |

- 300 requests for reading a run, 200 for creating one, 100 for lists, 5 to 50 for large ones. For fewer than 100 values, the P99 is simply the longest.
- **One process creates about 100 runs per second**, and answers 260 to 350 requests for a run. More at once only makes them wait: that is one core.
- **A workflow of 10,000 steps takes about 0.3 seconds to read and 0.6 to start.** During parts of that, the process can't answer anybody else.

## Large definitions and the garbage collection

`plan.py`, without any service. Milliseconds, median of 7, longest in brackets:

| Steps | Size | Reading JSON | Checking the format | Checking and planning | Memory of the plan |
| --- | --- | --- | --- | --- | --- |
| 100 | 15 KiB | 0.1 (0.1) | 0.9 (1.0) | 2.0 (2.3) | 0.9 MiB |
| 1,000 | 158 KiB | 0.8 (0.9) | 9.3 (77.3) | 21.2 (22.2) | 5.2 MiB |
| 10,000 | 1,590 KiB | 8.4 (9.1) | 111.4 (194.8) | 402.5 (422.9) | 48.9 MiB |

How long the garbage collection stops everything, while plans of 2,500 steps are kept, as a worker does:

| Plans kept | One collection of the oldest generation | Memory of the process |
| --- | --- | --- |
| 0, 0 steps | 0.02 ms | 151 MiB |
| 5, 12,500 steps | 27.44 ms | 156 MiB |
| 20, 50,000 steps | 90.45 ms | 253 MiB |

## Processes

| | Orchestrator | Worker | Together |
| --- | --- | --- | --- |
| Without work: memory, threads, open files | 76 MiB, 1, 12 | 75 MiB, 1, 9 | |
| Processor | 2.2 % of a core | 0.1 % | |
| Connections to PostgreSQL | 3 + 1 | 1 | |
| Busy: memory, threads, open files | 78 MiB, 2, 12 | 79 MiB, 3, 13 | |
| Connections to PostgreSQL | 3 + 1 | | 7 for two workers |
| Connections to Redis | | | 6 without work, 8 busy |
| Transactions without work | | | 12 each second |

PostgreSQL's container used 40 MiB without work and 48 busy, the one of Redis 4 to 5.

### Too many workers for the connections

`max_connections` was 25, eight workers and an orchestrator may want 60. 40 runs of 25 steps:

| Workers | Refused connections in the logs | Runs that ended | Processes that ended | Time |
| --- | --- | --- | --- | --- |
| 3 | 0 | All 40 | 0 | 4.4 s |
| 8 | 114 | All 40 | 0 | 5.2 s |

**Nothing was lost.** Claims and results were tried again. It is only visible in the logs, and only as "PostgreSQL did not answer", which leads in the wrong direction. A small and short load, so R7 is still needed.

## Redis alone

The real `TaskStream` without PostgreSQL and without engine, 10,000 messages, file on disk, one Python process for everything:

| Consumers | Sent per second, 20 at once | Received and acknowledged per second | Acknowledging, median |
| --- | --- | --- | --- |
| 1 | 19,259 | 1,238 | 0.60 ms |
| 4 | 19,257 | 2,251 | 0.67 ms |
| 8 | 16,248 | 2,380 | 1.28 ms |

That is at least six times what the engine reaches. The limit here is the one Python process of the test, not Redis.

## Storage

200 chains of 10 and 2 runs of 1,000 steps with small data, so 4,000 steps: **1,313 bytes for each step** with indexes, 760 after `VACUUM FULL`. Attempts take 26 % of it, events and steps 24 % each, outputs 12 %, runs 10 %.

## Logs

With the default level, a run leaves "Run started" and "Run finished", together about 400 bytes. A step that succeeds leaves nothing. The size of the entry that is [proposed](../architecture/distributed-tracing.md#structured-logs) for each step, about 300 bytes, is an estimate.

## A sampler that records nothing

100,000 random UUIDs as trace IDs, share that is recorded:

| Asked for | 1 % | 10 % | 40 % | 50 % | 60 % | 75 % | 90 % |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `TraceIdRatioBased` | 0 | 0 | 0 | 0 | 39.9 % | 100 % | 100 % |
| The last 56 bits instead | 0.97 % | 9.98 % | 39.9 % | 49.8 % | 60.0 % | 75.1 % | 89.9 % |

What follows is in the [tracing design](../architecture/distributed-tracing.md#if-it-is-built).

## Backup and restoration

PASS, 29 of 29 checks, throwaway data, 2026-12-27. Details: [rehearsal](../architecture/backup-restoration.md#the-rehearsal-of-2026-12-27).

## Not run

| | Why |
| --- | --- |
| Every test over a long time | Not allowed in this milestone, and planned for [2D.5](../architecture/reliability-testing.md#stability-over-a-long-time) |
| Several machines | There is only one |
| 10,000 steps, wide joins, conditions, mixed, many retries, many recoveries | Measured before in [2B](phase-2b.md), [2C.2](phase-2c2.md), [2C.4](phase-2c4.md) and [2C.5](phase-2c5.md), or part of the suite of 2D.3 |
| Large results with several workers | 2D.3 |
| Memory of the API process | The measurement didn't record anything |

Raw values of the series are in [phase-2d-baseline.jsonl](phase-2d-baseline.jsonl), each line with the name of its series. The programs of these trials aren't in the repository, because most of them change the engine. 2D.1 and 2D.3 bring what is worth keeping into `tests/benchmarks/`.

## The method

For every benchmark of Phase 2D. **Most of it exists** in `tests/benchmarks/` (`load.py`, `scaling.py`). What is new is marked.

| | Rule |
| --- | --- |
| Environment | Written into each report: commit, processor, cores, memory, disk, versions, settings, what else was running. **Nothing else runs meanwhile.** |
| Stack | Disposable, own Compose project, `LOG_LEVEL=ERROR` for all variants, unless the logs are the subject |
| Start | Wait until every worker has reported, not for a fixed time |
| Warm-up | **New:** one run of the same shape, which doesn't count. It fills the caches of plans and of prepared statements. |
| Repetitions | At least 7 for each variant in a comparison, 5 for a table |
| Order | Variants **in turn** (A B C, B C A, …), because the machine gets slower and faster over minutes |
| Data | Built-in nodes and the waiting nodes of the tests, with a fixed seed. Inputs of 100 bytes. **New:** also 10 KB and 1 MB. |
| Report | Median, P95, P99, longest, number of values. For a comparison the median **of the differences within a round**, with a 95 % interval by resampling. No P99 for fewer than 100 values. |
| Raw data | As `.jsonl` next to the report. **Unfavourable results stay in it.** |
| Verdict | *Better* or *worse* only if the interval doesn't contain 0. Otherwise *not provable*. |

### Shapes and sizes

| Shape | 10 | 100 | 1,000 | 10,000 | What it shows |
| --- | --- | --- | --- | --- | --- |
| Chain | yes | yes | yes | on demand | Delay of each step, no parallel work |
| Wide fan-out | yes | yes | yes | yes | Lock on the run |
| Wide join | – | yes | yes | yes | One step with many inputs |
| Conditions | yes | yes | yes | – | Skipped branches |
| Nested conditions | yes | yes | – | – | Rules of the core |
| Independent runs of 10 | 1 | 10 | 100 | 1,000 runs | Scaling with workers |
| Short and long steps mixed | – | yes | yes | – | Fairness |
| Many retries, 30 % of the attempts fail | – | yes | yes | – | Waking, parking. Switch open only in the test's stack. |
| Many recoveries, every second run is continued | – | yes | yes | – | Creating from an old run |

With 1, 2, 4 and 8 workers. **More only on a machine that has at least as many cores as workers, plus two.** On four cores, eight workers mostly show how they compete for the processor.

### What is measured

| | How |
| --- | --- |
| Throughput | Accepted steps, divided by the time from the first claim to the last result |
| Duration of a step: median, P95, P99, longest | From ready to finished, and each phase |
| Transactions, statements, waiting for locks | `pg_stat_statements`, `pg_stat_database`, `pg_stat_activity` every 10 ms |
| Resources | Processor and memory of each process and container |
| Recovery | From the breakdown to the next accepted result |
| Fairness | Longest waiting time of small runs beside a large one, divided by the time alone |
| Queue | Ready steps every second. After the load it has to return to 0. |

**One machine and several are different experiments.** Here, all parts share four cores and there is no network between them. A result from several machines gets its own table, with the measured delay between them. **None exists: NOT RUN.** Neither are there comparisons with other products. That would need the same work, the
same guarantees and the same machine.
