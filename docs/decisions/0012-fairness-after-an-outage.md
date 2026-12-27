# 0012: Fairness between new runs and very many due retries

Status: **accepted by the owner on 2026-12-26: option D, with the goals below.** Built as milestone 2C.5: see [what was built](#what-was-built) and the
[verification](../reviews/phase-2c5-verification.md). The [switch](../architecture/phase-2c-readiness.md#the-switch) stays closed. Everything up to the goals is as it was proposed on 2026-12-25, and
describes the time before.

## Context

The [measurement of 2C.2](../benchmarks/phase-2c2.md#ten-thousand-retries-at-the-same-moment) showed a weakness: if 10,000 runs become due at the same moment, **a small new run takes half a minute in the
middle, and up to a minute**. Jitter spreads the retries of a failing service. So this only happens after an outage of FlowForge itself, when everything is due that became due meanwhile.

There are **two queues, one behind the other**, and that is why no single change helps:

1. **The start.** A new run starts only while fewer than 1,000 are active (`ENGINE_MAX_ACTIVE_RUNS`). Runs that wait for a retry are [parked](../architecture/retry-scheduling.md#parked-runs) and don't
   count. Waking makes them active, 100 at a time, **without asking for this limit**. After five seconds, 10,000 are active and no new run starts.
2. **The turns.** The dispatcher prefers runs of which no step was ever claimed, and then those whose last claim is the longest ago. A woken run has waited, so it is always before the second step of a
   new one.

Nothing gets lost or is done twice in any of the variants. This is only about who waits.

## Options

| Option | Advantages | Disadvantages |
| --- | --- | --- |
| **A. Leave it** | Nothing to build. All retries are ready after five seconds. | New work stands still for a minute after a large outage, longer with more runs or slower nodes |
| **B. Room**: a due run is woken only if fewer than 1,000 are active. While new runs wait as well, they get every other place. | The limit is true for all runs. No storm of ready steps in PostgreSQL. | Alone it doesn't help. A due retry can wait for a place. |
| **C. Turns**: the dispatcher sends a step that is tried again and any other one in turn | New runs pass the storm | Alone it helps hardly at all, because new runs don't start |
| **D. B and C together** (recommended) | New runs notice almost nothing | Two changes. Retries need longer. |
| E. B, and a woken run goes to the end of the queue | A smaller change than C | New runs still wait for one turn of 1,000 runs |
| F. Keep places for new runs, for example 100 of 1,000 | Simple | If new runs always fill the other 900, no retry is ever woken. **That is starvation**, and B avoids it with every other place. Not tried. |
| G. New runs ignore the limit | Simple | They wait in the second queue instead, and the limit of active runs is gone. Not tried. |
| H. Weights for each workflow or customer | Fair between people as well | Much larger, needs new columns, and there are no users before Phase 5. Not tried. |

## Measured

Prototypes of B, C, D and E outside the repository, with real processes: one orchestrator and four workers on the [machine](../benchmarks/phase-2c4.md) of all benchmarks.

**Storm:** 10,000 runs with one due step each. Every two seconds a small new run starts.

| | A small new run: median, longest | All retries have ended | Transactions that wake |
| --- | --- | --- | --- |
| A. As it is | **29.5 s, 59.0 s** | 61 s | 100 |
| B. Room | 34.4 s, 67.0 s | 69 s | 1,733 |
| C. Turns | 26.2 s, 57.3 s | 65 s | 100 |
| **D. Both** | **0.37 s, 0.72 s** | 68 s | 1,765 |
| E. Room, and the end of the queue | 7.3 s, 8.7 s | 72 s | 1,608 |

D was measured twice: 0.36 and 0.82 s in the repetition. A is close to the three series of 2C.2. The others were measured once.

**Crowd**, the opposite: 6,000 new runs are waiting to start, and 1,000 retries become due.

| | A due retry has ended: median, longest | All new runs |
| --- | --- | --- |
| A. As it is | 3.9 s, 7.7 s | 125 s |
| **D. Both** | 6.3 s, 11.8 s | **145 s** |
| E. Room, and the end of the queue | 5.0 s, 10.5 s | **146 s** |

- **What D costs:** retries of a storm end about 10 % later. In the crowd, they need half as long again, and all new runs together took 16 % longer. E is as slow there, so it
  probably comes from the room, not from the turns. The prototype counts the active runs in every round, which can be avoided. Measured once.
- **Nobody starves:** in the crowd, retries went on although new runs waited all the time, and in the storm it was the other way round.
- No transaction took longer than 100 ms, and never more than 17 messages waited in Redis, in every variant.

**Not measured:** storms of runs with many steps left. After the retry, their further steps count as ordinary ones. At most 1,000 such runs are active, so a new run may wait for one turn of
them, as today beside 1,000 ordinary runs.

## Recommendation

**D, in a small corrective milestone of its own (2C.5), before the switch is opened and before 2D.**

- *Why a milestone of its own:* it changes the accepted order of the dispatcher and the accepted time at which a due step is woken. Both are at the centre of execution, so it needs tests with real
  processes, broken protections and all benchmarks again. It doesn't need a migration, a new setting or a change of the API.
- *Why before 2D:* nothing in 2D depends on it technically. But the switch should wait for it, and the dashboards of 2D would otherwise be made for an order that is about to change.
- *If the switch may be opened earlier:* A is correct and safe. It is only unfair, after a large outage, for about a minute for each 10,000 runs.

What would change for people:

| Situation | Now | With D |
| --- | --- | --- |
| Fewer than 1,000 runs are active | A due retry becomes ready at once | The same |
| More | It becomes ready at once and waits for its turn | It waits for a place. The interface goes on showing "waiting", with a time that has passed. |
| Its run has a deadline | It can pass while the step waits for its turn | It can also pass while it waits for a place |
| Cancelling | At any time | The same |

## What the milestone would have to show

1. Storm: a small new run takes at most 2 seconds for 99 %. All retries end at most 15 % later than now.
2. Crowd: neither kind stops for longer than 15 seconds, and all runs together take at most 5 % longer than now.
3. A pass of the dispatcher still takes at most 5 ms beside 100,000 parked runs, and a due step beside idle workers is ready within a second.
4. Storms of runs with several steps, runs with deadlines, a change of the orchestrator in the middle, and T-8, T-13 to T-15, T-20 and T-21 again.

These numbers are proposals. The owner decides about them together with the option.

## What was built

Added on 2026-12-26. The rules are those of option D. These details are different from the prototype, or were open:

| Detail | Why |
| --- | --- |
| Every other place is counted over time, not in each round | New runs start one at a time. With half of the places in each round, retries would have got nearly all of them. |
| Places are only counted while something is due | The prototype did it in every round |
| A run that is active anyway needs no place for its retry | It has one already, and would otherwise wait behind thousands of others |
| The kinds also take turns if a single place is free, because the dispatcher remembers the last one | The prototype preferred ordinary steps then, so retries could have starved |
| Only the next step of a run decides about its kind | Looking for retries among all ready steps of large runs [was too slow](../architecture/dispatch-reconciliation.md#which-steps-first) |
| Without retries, the dispatcher uses the simple query as before | Otherwise [all passes](../architecture/dispatch-reconciliation.md#which-steps-first) would take longer |

As expected, there is no migration, no setting and no change of the API.
