# 0010: One active orchestrator, many workers, and how they stay quick

Status: accepted by the owner on 2026-12-24 with milestone 2B, including the [three changes](#what-changes-compared-with-earlier-decisions) compared
with earlier decisions. The owner had asked for independent workers, one active dispatcher, a registry in PostgreSQL and measured corrections.
Carries out P2-5 and P2-6 of [0009](0009-redis-delivery.md) and the last point of [0005](0005-one-engine-process-in-phase-1.md), which stay as they are.

## Context

In milestone 2A several engines on one large run were slower than one. Measured with a run of 1,000 parallel steps, there were two
reasons:

1. **Loading the whole state.** Each engine remembers the state of its runs. As soon as another one had changed a run, the memory was
   out of date, and the engine loaded all 1,000 steps again **while it held the lock on the run**. With two engines, the lock was held for 8.2 ms
   instead of 4.4 for each claim, and the other engine waited for it.
2. **A dispatcher in every engine.** Four engines sent the same steps, and tried to claim each one 2.4 times.

The [benchmark](../benchmarks/phase-2b.md#why-it-was-slow) has the complete profile.

## Decisions

### The corrections, in the order in which they were measured

1. **Catch up instead of loading.** After locking a run, a process reads only the events since the one it remembers, and the core applies
   them again. If anything doesn't fit, it loads everything as before: no plan yet, a gap in the numbers, an event of a newer release,
   `run_recovered`, or more than 100 missed events.
2. **One statement for each event.** The step, the attempt, the outputs, the run and the event are saved by one statement
   with several parts, instead of up to six statements one after another.
3. **One active dispatcher**, together with the orchestrator.
4. **Fewer questions around it.** A pool notices a broken connection by its state, not by three round trips before each transaction. The size of the
   inputs and the inputs themselves are one query.

No check was removed. Each change of a run is still decided by the core, under the lock, from a state whose number was compared with
PostgreSQL. Nothing outside PostgreSQL holds the truth.

### The processes

5. **Two roles, one image**: `orchestrator`, which includes the dispatcher, and `worker`. `ENGINE_ROLE=all` is both, for development.
6. **The leadership is an advisory lock** of PostgreSQL on a connection of its own, which PostgreSQL ends after 10 seconds without a sign of life.
   See [dispatcher ownership](../architecture/dispatcher-ownership.md).
7. **Workers wake the dispatcher through Redis**, with a second stream that keeps one entry. Losing it costs 0.5 seconds.
8. **A registry in PostgreSQL** that never decides whether an attempt is lost. [Leases do that.](../architecture/worker-heartbeats.md)
9. **A worker leaves a step alone** if it doesn't know the type of node and another worker of the last day did. See
   [workers that differ](../architecture/distributed-claiming.md#workers-that-differ).
10. **Limits everywhere**: connections for each process, runs in progress, and a fixed time to stop. PostgreSQL ends a transaction whose process
    [stands still](../architecture/transaction-boundaries.md#when-a-transaction-doesnt-end), so that a frozen worker can't stop the others.

## What changes compared with earlier decisions

| Before | Now | Why |
| --- | --- | --- |
| A step of a type without a handler always failed with `unsupported_node` | Only if no worker knew the type within the last day | Otherwise an update would fail runs that a new worker could execute |
| A lost attempt of a type without a handler was repeated | It fails with `outcome_unknown` | Only a handler says whether repeating is harmless. This corrects a gap in what [0008](0008-leases-and-recovery.md) decided. |
| The Compose service `engine` | `orchestrator` and `worker` | See [updating](../architecture/distributed-workers.md#updating-to-a-new-version) |

## Alternatives

| Instead of | Why not |
| --- | --- |
| **Saving several events of a run in one transaction** (batching) | Tried in a prototype: with 8 changes at once, the lock is held for 1.7 ms instead of 2.6 for each. Only one large run with very short steps would gain from it. But results would have to wait for each other, one that is refused would affect the others, and a crash would lose several at once. Not worth it before a real workflow needs it. P2-9 is measured again in 2D. |
| **Giving the steps of one run to few workers** (run affinity) | Its purpose is a memory that is never out of date. Since the first correction, being out of date costs 0.2 ms for each change. In return, some workers would wait while others have too much to do, and a dead worker would hold up its runs. |
| **Deciding everything in the orchestrator**, with workers that only report results | A result and what follows from it would no longer be saved together, or each result would need one more transaction. All runs would share one process, and one process gets to about 120 steps per second. Today many runs get faster with more workers. |
| **A shared memory of states in Redis** | A second truth that may be wrong or lost. The owner excluded it. |
| **`NOTIFY` of PostgreSQL** to wake the dispatcher | Transactions with a `NOTIFY` commit one after another. Measured with pgbench and short transactions: 12,600 → 6,600 per second with 16 connections, 11,700 → 4,700 with 32. |
| **A row with an end as leadership, or a lock in Redis** | See [dispatcher ownership](../architecture/dispatcher-ownership.md#alternatives) |
| **Orchestrator and dispatcher as two processes** | Two leaderships instead of one, and no part of it needs more than one process |
| **A stream for each type of node** | Workers would only get what they can execute. But fairness and the backlog would have to work across all streams. Useful when groups of workers differ for good, which nobody needs yet. |
| **Giving an unsuitable message back at once** (`XNACK`) | The same worker would get it again immediately, in a circle without a pause |
| **A larger backlog for more workers** | Measured with 8 workers and backlogs of 20, 64 and 200: the same speed within the noise. But with 200, messages waited more than ten times as long in Redis, which is what fairness needs to avoid. |

## Consequences

- One large run with short steps doesn't get faster with more workers. Four are about as fast as one, and eight are 12 % slower. In milestone 2A it was 53 and 55 %.
  The lock on the run is the limit, and it is what keeps decisions correct.
- Many runs, and steps that take a while, get faster with more workers.
- There are more connections to PostgreSQL. With the defaults, 100 are enough for 11 workers.
- The orchestrator needs a direct connection to PostgreSQL, not one through a proxy that shares connections.
- PostgreSQL 14 or newer is needed, for `idle_session_timeout`.
- One statement with several parts is harder to read than several statements. In return, a transaction can't be interrupted between them.
