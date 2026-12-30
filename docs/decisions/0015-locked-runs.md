# 0015: Going on beside a run that stays locked

**Status: refused on 2026-12-30, after a trial.** The owner allowed the trial on 2026-12-29 under the [rules below](#rules-for-the-decision-after-a-trial) (O-6 of [decision 0013](0013-observability-and-reliability.md)). [It met the goal beside a locked run](../benchmarks/phase-2d-locked-runs.md), 0.4 s instead of 8.7, **but without a lock the P99 of the wait was 7.0 % longer, and 5 % was the limit.** The behaviour of today stays, as a documented exception. The text below is the proposal as it was tried.

It changes how workers wait for a run and what the dispatcher counts. Both were approved with F-24 and decision 0012, so nothing is changed before somebody agrees.

## The problem

While somebody keeps one run locked, steps of all the others wait up to [8.2 seconds](../benchmarks/phase-2d-baseline.md#one-locked-run-beside-small-ones) instead of 0.3. Nothing is lost or executed twice. FlowForge itself never locks a run for so long.
It happens if PostgreSQL is very slow for one connection, or if somebody works in the database by hand.

There are two reasons, and correcting one of them doesn't help:

1. **A worker claims one step after another.** If the first one has to wait for a lock, all behind it wait too.
2. **The dispatcher limits what waits in Redis to 20 steps, whoever they belong to.** Steps of the locked run stay there, others are used up. After a few rounds, all 20 belong to the locked run, and nothing else is sent.

| Trial | 1 | 2 | Result |
| --- | --- | --- | --- |
| Next message after 250 ms | Corrected | – | No gain |
| All messages at once | Corrected | – | No gain |
| Leave and limit, first version | Corrected | At most half of the room for each run | Half the delay, but one large run four times slower |
| Leave and limit, second version | Corrected | The same, refilled earlier | Up to 19.6 s |

The limit for each run was the mistake: it also hits a run that is only large.

## Proposal

**The dispatcher recognizes a run that is held up by one fact it already has: others are overtaking it.**

- A run is *held up* if a step of it was sent more than 500 ms ago and isn't claimed, **and** the run had no claim since, **and** another run had one that is more than 500 ms younger than that sending. Messages are used in their order. So whoever is overtaken for so long isn't only waiting for a free worker.
- While a run is held up, its steps don't count for the 20, and no further ones of it are sent. As soon as one is claimed (`claimed_at`), it is a run like the others.
- If all workers are busy, nobody overtakes anybody. So the limit of 20 stays complete exactly when it is needed. If only one run exists, nothing changes at all.
- `claimed_at` and `dispatched_at` exist. **No new column, table, message or lock.**

**A worker waits for one step of a run at a time, and meanwhile claims those of others.**

- At most one claim for each run is waiting in a worker. Other messages of this run stay behind it, in their order. They use none of its places for steps.
- The wait for the lock stays in line as today, with the same time limit. **So F-24 isn't touched**: a worker neither gives up earlier nor comes back more often, and the recovery of lost attempts competes with fewer waiting workers than today.
- A worker takes at most as many messages as today plus those that wait behind a locked run. The dispatcher sends at most 20 of them.

## What could go wrong

| Risk | Why it should hold | How it is tested |
| --- | --- | --- |
| A step is forgotten | Nothing is acknowledged before PostgreSQL has decided. What a worker keeps for too long is sent again, as today. | Kill a worker that has messages behind a lock |
| Too much is sent | Only held-up runs don't count, and each stops at what it had | 50 locked runs at once: never more than 20 for each, and a fixed maximum of 100 together |
| One large run gets slower | It is never overtaken while its own claims go on | One run with 1,000 steps, 4 and 8 workers: at most 5 % slower |
| A busy run loses its turn (F-24) | The order for the lock stays the one of PostgreSQL | All tests of F-24, contention, fairness and the mutations |
| After the lock, one worker has all steps of the run | They were spread when they were sent. Free workers get the next ones. | Two workers, 20 steps, lock for 8 s |

## Rules for the decision after a trial

Five rounds, alternating with today, on a quiet machine. **Built only if** the P99 beside a locked run is at most 1 s in every round, no other workload is more than 5 % slower, and all tests above pass. Otherwise it is refused like the four before,
and the behaviour of today stays a documented exception.

## Alternatives

- **Ask PostgreSQL which runs are locked** (`pg_locks`, `pgrowlocks`, or a test lock with `SKIP LOCKED`). A busy large run is locked for 90 % of the time, so a look at one moment proves nothing. `pgrowlocks` also reads the whole table.
- **The worker reports a locked run**, in a new table or message. More to write and to clean up, for something that two existing times already say.
- **A shorter time limit for claims.** This is what F-24 corrected: whoever gives up loses the place in line.
- **Leave it as it is.** Reasonable while nobody locks runs by hand. The timeline shows such a wait as `queue`.

## Question for the owner

**May this be tried, and built if it meets the rules above?** Answered: tried, and not built. The target "P99 ≤ 1 s beside a locked run" stays **not met**.
