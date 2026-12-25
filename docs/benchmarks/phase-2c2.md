# Benchmark of retries, milestone 2C.2

Measured on 2026-12-25 on **one machine with 4 virtual cores** (Intel Xeon, 2.1 GHz) and 15 GiB. PostgreSQL 17.12 and Redis 8.12.2 run in Docker with the settings of the tests, and
share the cores with all workers. Nothing else ran meanwhile, with [one short exception](#ten-thousand-retries-at-the-same-moment). These are measurements, not guarantees.

```bash
uv run python tests/benchmarks/retries.py [waiting] [waking] [cancelling] [latency] [storm]
```

Four numbers are the **median, P95, P99 and the longest**. The goals are from the [plan](../architecture/phase-2c-readiness.md#benchmarks), which was accepted before
anything was built.

## In short

| Measurement | Goal | Result |
| --- | --- | --- |
| Looking for due steps, with 100,000 waiting | ≤ 1 ms | **PASS**: 0.04 / 0.07 / 0.08 / 0.09 ms in PostgreSQL. With its transaction, as the orchestrator sees it, 1.3 / 2.4 / 2.8 / 3.7 ms. |
| Making 10,000 due steps ready | ≤ 5 s | **PASS**: 1.1 to 1.8 s |
| Its longest transaction | ≤ 100 ms | **PASS**: 50 ms |
| A pass of the dispatcher beside 100,000 parked runs | ≤ 5 ms | **PASS** for 99 %: 1.7 / 2.6 / 3.2 ms. The longest of 300 took **5.7** ms. |
| From due to ready, for 99 % of the steps, without overload | ≤ 1 s | **PASS**: 0.52 s |
| Steps per second without retries, compared with the release before | At most 5 % fewer | **PASS**: 0.3 % fewer to 5.1 % more, in four loads. [The numbers scatter much more than that](#without-retries). |
| Cancelling a run with 10,000 waiting steps | ≤ 1 s | **PASS**: 0.27 s was the longest of 5 |
| Transactions per second while nothing happens | ≤ 12 | **PASS**: 11.2. In 2B it was 7.2. |
| 10,000 runs due at the same moment: messages that wait in Redis | ≤ 20 | **PASS**: 17 |
| The same: no attempt twice | – | **PASS** |
| The same: no transaction longer than 100 ms | ≤ 100 ms | **PASS**: 73 ms was the longest of 76,610. [Before the last correction](#pauses-of-python), 10 of 60,510 took longer. |
| A small run beside 10,000 runs that were just woken | None | **30 to 32 s in the middle, up to 64 s**. [For the owner to decide](../reviews/phase-2c2-verification.md#for-the-owner-to-decide). |

"The first page of failures" belongs to 2C.3.

## Waiting steps

100,000 runs that wait for a retry, compared with none. Each number comes from 300 repetitions. In milliseconds.

| | Nothing waits | 100,000 wait |
| --- | --- | --- |
| Looking for due steps: only the search in PostgreSQL | 0.04 / 0.07 / 0.08 / 0.09 | 0.04 / 0.07 / 0.08 / 0.09 |
| The same with its transaction | 1.4 / 2.3 / 3.3 / 3.7 | 1.3 / 2.4 / 2.8 / 3.7 |
| Looking for a run whose deadline has come | 1.6 / 2.6 / 2.9 / 3.5 | 2.2 / 3.2 / 3.5 / 6.3 |
| A pass of the dispatcher | 1.6 / 2.4 / 2.7 / 2.9 | 1.7 / 2.6 / 3.2 / **5.7** |
| Looking for a run to start | 2.0 / 3.0 / 3.4 / 7.9 | 2.4 / 3.2 / 4.3 / **65.0** |
| `GET /operations` | 3.0 / 4.3 / 4.8 / 6.5 | **50.5 / 63.0 / 66.7 / 71.8** |
| Checking the flag `parked`, once after a start | 32 | 102 |

- What the orchestrator repeats all the time doesn't depend on how much waits. That is what the small indexes and the flag are for.
- **The operations API gets slower**, because it counts the waiting steps. That is fine for a person who looks, and not for a program that asks every few seconds. Metrics
  are milestone 2D.
- **A single pass of the dispatcher can take longer than 5 ms.** Of the 300, the longest took 5.7. Three earlier series gave the same picture.
- The 65 ms were a pause of the process that measured, not of PostgreSQL: the [garbage collection](#pauses-of-python) of Python, which an engine avoids and this script doesn't. It was
  101.6 ms in an earlier series. In a repetition with 1,800 searches one took 71 ms, and 68 of them were that.

## Making steps ready

9,999 or 10,000 steps that are due at the same moment, woken by the code of the orchestrator without anything else.

| | Together | Each transaction, ms |
| --- | --- | --- |
| 10,000 runs with one step | 1.59 s | 13.2 / 17.6 / 18.4 / 39.5 |
| 100 runs with 100 steps | 1.27 s | 10.2 / 13.8 / 15.9 / 46.0 |
| 1 run with 9,999 steps | 1.20 s | 9.4 / 13.3 / 20.5 / 44.2 |

Three earlier series needed 1.44 to 1.80 s for the first case, and 49.6 ms was the longest transaction.

**Cancelling** a run with 9,999 waiting steps through the API: 182 / 255 / 267 / 270 ms, 5 times.

## From due to started

1,500 retries within 30 seconds, about 50 in each. One orchestrator and two workers as processes of their own, as in production.

| | ms |
| --- | --- |
| From due to ready | 273 / 501 / 524 / 537 |
| From due to started | 379 / 639 / 710 / 765 |
| Each transaction that wakes | 9.6 / 14.9 / 19.7 / 19.9 |

Most of it is the pause of the orchestrator, `ENGINE_POLL_SECONDS`, which is 0.5 s. A retry never starts too early.

## Ten thousand retries at the same moment

10,000 runs with one step each, all due in the same second, with one orchestrator and four workers. Every two seconds somebody starts another small run. Twice, one after
another:

| | First | Second |
| --- | --- | --- |
| All steps ready after | 5.9 s | 5.4 s |
| All runs ended after | 66.0 s | 60.9 s |
| Messages that waited in Redis, at most | 17, usually 11 | 17, usually 11 |
| Transactions that wake, ms | 29.7 / 44.7 / 54.1 / 60.9 | 29.0 / 46.0 / 50.9 / 52.4 |
| All others of the orchestrator, ms | 3.7 / 10.1 / 16.3 / 59.8 | 3.6 / 9.5 / 15.2 / 56.8 |
| Those of the workers, ms | 10.8 / 23.8 / 30.8 / 73.2 | 10.1 / 21.8 / 27.1 / 72.5 |
| Longer than 100 ms | **0 of 38,440** | **0 of 38,170** |
| Time that a small new run took, seconds | 32.4 / 60.8 / 63.3 / 64.0 | 30.4 / 56.0 / 58.3 / 58.8 |

During the first one, two short checks of code ran on the same machine. Three earlier series needed 57 to 59 s.

**Nothing was lost or done twice.** Each run succeeded, each step had exactly two attempts, and the service outside was called exactly once for each of them.

**New runs wait.** The orchestrator starts a run when fewer than 1,000 are in progress, and the 10,000 that were woken count. After that, each run gets its turn. So a small new
run took half a minute in the middle, and up to 64 seconds. The design expects that, and set no goal. What could be done is
[for the owner to decide](../reviews/phase-2c2-verification.md#for-the-owner-to-decide).

### Two slow queries that this measurement found

The first series missed the goal by more, and showed two weaknesses of the dispatcher. Both had the same reason: 10,000 steps became ready within seconds, and the
statistics of PostgreSQL still said that there are hardly any.

| | A pass of the dispatcher with 10,000 ready steps |
| --- | --- |
| The query of 2B | 80 ms |
| Corrected query, if PostgreSQL made its plan while 400 to 1,200 steps were ready | 44 ms. It used the wrong one of two indexes, and kept that plan. |
| With the smaller index of migration `0005` | 3 ms, whenever the plan was made |

Why, and what was changed: [cost of the dispatcher](../architecture/dispatch-reconciliation.md#cost). In the storm, 95 % of the transactions of the orchestrator took up to 43 ms
before, and up to 9 or 10 now.

### Pauses of Python

Before the last correction, both series missed the goal: 6 and 4 of 30,255 transactions of the workers took longer than 100 ms, up to 150. All of the remaining ones came from Python
itself. Now and then it looks through everything in memory for what isn't used any more, and stops the whole process for that: 60 to 130 ms. Each long transaction contained one
of these pauses, seen by noting both in the same process.

Most of what it looked through was the code of the libraries, which never goes away. **Now an engine leaves out what was loaded at its start**
([one line](../architecture/execution-engine.md#loops)). The longest transaction of 76,610 took 73 ms since then. This has been so since Phase 1, and it isn't about retries.

## Without retries

Workflows without retries, with the accepted release `513a948` and with this one. One orchestrator and four workers. Six rounds each, in turn, so that both see the same machine. Steps
per second, the median and the range:

| Load | Before | Now | Difference |
| --- | --- | --- | --- |
| One chain of 100 steps | 38.3 (36 to 43) | 39.2 (36 to 44) | +2.3 % |
| One fan-out of 1,000 steps | 89.3 (76 to 105) | 91.8 (79 to 95) | +2.8 % |
| 40 fan-outs of 25 steps | 184.2 (142 to 215) | 193.6 (176 to 201) | +5.1 % |
| 100 chains of 10 steps | 173.0 (162 to 200) | 172.6 (141 to 178) | −0.3 % |

- **The differences are smaller than the scatter**, which reaches 40 % between two rounds of the same release. So this shows that nothing got much slower, and not that anything got
  faster.
- **Before the [last correction](#pauses-of-python) it was closer.** Two series with ten rounds together gave −2.3 % for one fan-out of 1,000 steps, and **−5.2 %** for 40 fan-outs
  of 25, which is a little more than the goal allows. Four rounds gave −1.1 and +1.9 % for the two others.
- **There is a little more work.** 0.1 to 0.8 more statements for each step, which was 16 to 24, and 6 to 19 % more processor time of the orchestrator, which needed up to 0.4 cores. It
  looks for due steps and deadlines in each round, also if no workflow uses them.
- The time from the start to the end of a step didn't change: 24 ms in the middle and 57 for 99 % with 40 fan-outs, before 25 and 55. Neither did the memory.

## Beside a run that stays locked

The owner accepted the correction of F-24 with a [weakness](f24-recovery.md#beside-a-run-that-stays-locked), which was to be measured again: one run is kept locked for 8 of 10 seconds,
and a worker that waits for it can't start the other steps it has received. Four workers, two rounds each, in seconds:

| | Losses | Lost attempt saved | Started again |
| --- | --- | --- | --- |
| Before | 230 | 0.38 / 2.72 / 3.40 / 3.52 | 0.64 / 7.87 / 8.54 / **8.93** |
| Now | 241 | 0.37 / 2.56 / 3.08 / 3.48 | 0.64 / 7.82 / 8.61 / **8.73** |

**It is as it was: up to 8.7 seconds.** 2C.2 didn't change how a worker claims a step. It stays [recorded](../TECHNICAL_DEBT.md#planned-improvements). New small runs start after 270 ms in
the middle and 528 at most, before 260 and 516.

Runs that are locked **and** have a retry or a deadline that is due queue in the same loop as lost attempts. If a run has both, others may wait longer than in this table. That
wasn't measured.
