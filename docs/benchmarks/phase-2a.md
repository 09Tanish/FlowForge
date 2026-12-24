# What delivery through Redis costs, milestone 2A

Measured on 2026-12-23 on 4 virtual cores with 16 GB, PostgreSQL 17.12 and Redis 8.12.2 in Docker with the settings of the tests. **Before** is
Phase 1 as merged (`4a44c42`), where PostgreSQL handed out the steps. **After** is this milestone. Both ran on the same machine, one after the
other in the order before, after, after, before, before, after, with nothing else running. Unless a table says otherwise, the figures are the
**median of three measurements**. Read differences below 10 % as noise. The nodes do almost nothing, so this measures FlowForge alone.

```bash
uv run python tests/benchmarks/delivery.py
```

```bash
uv run python tests/benchmarks/load.py idle together processes
```

```bash
uv run python tests/benchmarks/engine.py 300 linear branching fan-out wide-join
```

## In short

| | |
| --- | --- |
| One large run with parallel steps | **About a third faster**: 39 → 52 steps per second |
| Many runs at once | The same: 58 → 57 |
| Chains, where only one step is ready at a time | **5 to 10 % slower**: 37.9 → 40.0 ms for each step |
| Doing nothing | The same for PostgreSQL. Redis gets 2.5 commands per second. |
| Memory of the engine | 7 to 9 MiB more |
| **Several engines on one large run** | **Slower: 40 → 28 steps per second with two, 39 → 22 with four.** Not supported yet, and the first task for milestone 2B. |

## One engine

| 300 nodes | Before: ms per step | After | Statements per step, before | After |
| --- | --- | --- | --- | --- |
| Chain | 37.9 | 40.0 | 16.2 | 16.2 |
| Branching | 38.1 | 41.4 | 16.5 | 16.5 |
| Fan-out | 27.8 | **20.5** | 15.2 | **13.4** |
| Fan-out with a join | 37.8 | 41.7 | 16.5 | 16.5 |

| 1,000 steps, engine as a process | Places | Before: steps per second | After | Step ms before, median / p95 / p99 | After |
| --- | --- | --- | --- | --- | --- |
| 1 run × 1,000 | 4 | 39 | **52** | 23 / 32 / 38 | 27 / 33 / 39 |
| 20 runs × 50 | 4 | 58 | 57 | 24 / 28 / 32 | 24 / 29 / 37 |
| 20 runs × 50 | 16 | 58 | 60 | 24 / 29 / 33 | 24 / 30 / 38 |
| 20 runs × 50 | 64 | 57 | 61 | 25 / 29 / 32 | 24 / 29 / 35 |

A step is measured from its claim to its saved result. The largest workflow that is allowed, 10,000 nodes as a fan-out, took 246 seconds,
or 24.5 ms for each step, with 176 MiB (one measurement).

| | Before | After |
| --- | --- | --- |
| CPU, one large run | 75 % of a core | 85 % |
| CPU, many runs | 89 % | 91 % |
| Peak memory | 69 to 74 MiB | 78 to 83 MiB |
| Idle: transactions per second | 6.4 | 6.4 |
| Idle: CPU | 2.0 % | 1.8 % |
| Idle: commands to Redis per second | 0 | 2.5: two questions whether the stream exists, half a blocking read |

- **Why parallel steps got faster.** Before, a claim skipped a run that was locked because a result was being saved, found nothing and waited for the
  next occasion. Now the worker knows which step it wants and waits a few milliseconds for the lock. The connections in use rose from
  1.3 to 1.8. The search is also shared by up to 20 steps, which saves about 2 statements for each.
- **One more correction came from these figures.** With parallel steps the engine loaded the whole state for 1 to 3 % of the events instead of
  0.3 %, because a claim that waits for the lock continues before the engine has remembered the last state. It now remembers it at the
  moment of the commit, and is back at 0.3 %. The figures above are from before this correction. A single measurement after it was the
  same within the noise: 39.9 ms for a chain, 20.1 for a fan-out.
- **Why chains got slower.** Each step takes one more hop: look for it, send it, receive it. Nothing else can happen meanwhile, as a chain
  has only one ready step.
- **Why many runs stayed the same.** The process needs a whole core, before and after.

## The way of one step

Median, 95th and 99th percentile in milliseconds, from three passes each.

| | Chain of 300 | 400 parallel steps | 20 runs × 20 steps |
| --- | --- | --- | --- |
| Look for steps, one query for up to 20 | 4.1 / 5.9 / 7.5 | 10.3 / 31.7 / 55.5 | 10.0 / 16.2 / 26.3 |
| **Send to Redis**, one command for up to 20 | 1.0 / 1.4 / 2.1 | 1.7 / 3.3 / 3.5 | 1.7 / 3.4 / 4.6 |
| Save the time of sending, beside the rest | 5.4 / 8.6 / 12.7 | 9.2 / 19.1 / 36.5 | 9.8 / 15.3 / 28.7 |
| **Dispatch: ready until sent** | 9.8 / 12.6 / 14.0 | see below | 23.9 / 39.7 / 54.6 |
| **Consumption: sent until received** | 0.4 / 0.5 / 0.7 | 271 / 361 / 379 | 345 / 435 / 470 |
| **Claim** | 11.6 / 14.6 / 17.6 | 15.7 / 21.4 / 28.1 | 17.5 / 25.4 / 36.7 |
| Acknowledge | 1.1 / 1.8 / 2.5 | 2.2 / 3.2 / 4.1 | 2.2 / 3.6 / 5.4 |
| Ready until claimed | 22.3 / 26.8 / 31.1 | see below | 396 / 496 / 519 |

- **Redis itself is quick.** Nearly all of the time is PostgreSQL and waiting for a place.
- With parallel steps, "sent until received" is the time in the queue: up to 20 steps wait for 4 places.
- 400 steps that are ready at the same moment can't all be sent at once. The last one waits for about 8 seconds, because the engine executes about 50 per
  second. They wait in PostgreSQL, which is the [backpressure](../architecture/backpressure.md).
- "Ready" is the start of the transaction that saved the result before it. So it contains the rest of that transaction, about 5 ms.

## Duplicates

| Load, 4 places | Steps | Sent first | Sent again | Refused claims | Most messages in the stream |
| --- | --- | --- | --- | --- | --- |
| Quick steps | 400 | 400 | **0** | **0** | 20 |
| Steps of 0.5 seconds, interval 30 s | 60 | 60 | **0** | **0** | 20 |
| Steps of 0.5 seconds, interval 1 s | 60 | 60 | 85 | 52 | 49 |

Without a failure nothing is sent twice, as long as the interval is longer than the time in the queue. The third row shows an interval that
is too short: 20 waiting steps need 2.5 seconds until the last one has its turn, so each is sent again meanwhile. **Every step was still executed once.** The remaining
copies expired.

## After a loss

From the loss to the next claim, always with a message that nobody had received yet:

| What is lost | Times | Median | Longest | Repeated attempts |
| --- | --- | --- | --- | --- |
| Everything (`FLUSHALL`) | 10 | 0.03 s | 0.17 s | 0 |
| The consumer group | 10 | 0.02 s | 0.02 s | 0 |
| Only the messages, while the stream stays. Interval 5 s. | 5 | 5.08 s | 5.09 s | 0 |

The last one can't be noticed, so it takes one interval: 30 seconds with the default. It needs someone who removes entries by hand.

## Several engines

One measurement before, two after. PostgreSQL shares the four cores.

| Engines | 40 runs × 50 steps, before | After | 1 run × 2,000 steps, before | After |
| --- | --- | --- | --- | --- |
| 1 | 59 | 56, 58 | 40 | **54, 52** |
| 2 | 97 | 93, 91 | 40 | **30, 26** |
| 4 | 122 | **100, 85** | 39 | **23, 21** |

**This is worse than before, and has to be solved in milestone 2B.** Two reasons:

1. **All engines now really work on the same run.** Each one remembers its state, but has to load it completely as soon as another one has changed it,
   and does so while it holds the lock. Before, the second engine skipped the locked run and did almost nothing, so that four
   engines were as fast as one.
2. **Every engine has a dispatcher**, and they send the same steps. With four engines and 1,000 steps, 934 claims were refused. This was found
   here and improved: a refused claim now takes neither the lock nor the state. In the same test 102 were then refused, and it reached 28 instead of 23
   steps per second.

Possible answers are one active dispatcher, loading only what has changed, and giving the steps of one run to few workers. The
consistency isn't part of the bargain.

## Not measured

Redis on another machine, long runs over hours (2D), and other settings of PostgreSQL.
