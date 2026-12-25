# Crash recovery

What happens to a step if the process that executes it, or PostgreSQL, stops at any moment. What several processes do then is in
[distributed recovery](distributed-recovery.md), and failures of Redis are in the [failure matrix](delivery-failure-matrix.md). Everything here is tested with real processes that
end themselves with `SIGKILL`, and with real containers.

## What is promised

| | |
| --- | --- |
| **One logical step** | A node is one step of a run, however often it is started |
| **Several attempts** | Each start has a number. A lost attempt is followed by the next number. |
| **One accepted result** | Exactly one attempt can end the step. Later or older results are ignored. |
| **Outside effects may repeat** | If a worker dies during a step, nobody knows whether the node has already done something elsewhere |

**FlowForge doesn't promise that a node is executed exactly once.** It promises that its result is accepted once.

## Moments of a crash

| The worker dies | What is saved | What happens next | Node executed |
| --- | --- | --- | --- |
| Before the claim is committed | The step is ready | Another worker gets its message after 10 seconds, or a new one, and claims it, attempt 1 | Once |
| After the claim, before executing | Attempt 1 is open | The orchestrator gives it up when the lease ends, attempt 2 | Once |
| During the execution | The same | The same | Possibly twice |
| Before the result is committed | The same. No part of the result is visible. | The same | Twice |
| After the result is committed | Step ended, next steps ready | Any worker continues with them | Once |

```mermaid
sequenceDiagram
  participant E1 as Worker
  participant P as PostgreSQL
  participant E2 as Orchestrator and another worker
  E1->>P: Commit: step running, attempt 1, lease until 12:00:30
  Note over E1: SIGKILL
  E2->>P: Other ready steps continue at once
  Note over E2,P: 12:00:30
  E2->>P: StepLost(attempt 1), step ready again
  E2->>P: StepStarted(attempt 2)
  E2->>P: StepSucceeded(attempt 2)
```

A restarted worker doesn't take over the leases of the old one, not even on the same machine. It can't
know whether the old process is really gone.

## When a lost attempt is noticed

**A lease decides whether an attempt is lost, and the orchestrator has to notice it.** These are two different times. Nothing happens before the lease
has ended, and what comes on top should be short.

| | How long | What decides it |
| --- | --- | --- |
| Until the lease ends | 20 to 30 s after a crash | `ENGINE_LEASE_SECONDS` |
| Until the orchestrator looks | Up to 0.5 s | `ENGINE_POLL_SECONDS` |
| Until it gets the run | Its turn in the queue of those who use the run | How many workers use it. [Measured](../benchmarks/f24-recovery.md) |

A part of the orchestrator does nothing else, so that new runs never wait for it. It works like this:

1. **Search** the open attempt whose lease ended first. That locks nothing.
2. **Queue for the lock on its run**, and only on this one. It holds nothing else meanwhile. After 1 second it gives up, and the next time after 2.5
   seconds: a tenth and a quarter of `DATABASE_TIMEOUT_SECONDS`.
3. **Look again, with the lock.** What the search has found doesn't count any more. An attempt that has ended, was renewed or was replaced is left
   alone.
4. **End all lost attempts of this run**, 100 at most, in one transaction.

If the run wasn't free in time, the transaction is rolled back and the log says `Recovery postponed`. The run gets its next turn after all those that
were waiting at that moment. New losses don't push it back any further.

**Why it queues:** workers wait for the lock on a busy run, and PostgreSQL passes it from one to the next. Until F-24 was corrected, the orchestrator
only looked whether the run was free at that moment, and with several workers it hardly ever was. The [review](../reviews/f24-lock-starvation.md) has
the details.

## Steps that must not be repeated

The [contract](node-contracts.md#repeatable) of a node says whether it is `repeatable`. All built-in ones are, because they only calculate. If an attempt
of another one is lost, the step **fails** with `outcome_unknown` instead of being repeated. A person has to decide. The same happens if the orchestrator
has no handler for the type, because then nobody can tell.

## No endless repetition

A step that kills its worker every time would be repeated forever. After `ENGINE_MAX_ATTEMPTS` (3) lost attempts it
fails with `recovery_limit_exceeded`.

## After a start

When an orchestrator becomes active, the core checks each unfinished run once with `recover`. It refuses a state that contradicts itself, and
completes steps that should have been decided. In normal operation it finds nothing, because decisions and results
are saved together. If it does complete something, it adds the event `run_recovered`.

## PostgreSQL disappears

- Nothing is claimed and nothing starts.
- A finished result is kept in memory and saved when PostgreSQL is back, if the lease isn't over by then.
  Otherwise the step is repeated.
- An error during a commit leaves open whether it arrived. Sending the same result again is harmless: the core
  recognises the repetition.
- No process ends. All of them ask again after at most 5 seconds.

## Proof

| Claim | Test |
| --- | --- |
| Each row of the first table | `test_a_run_continues_after_a_crash` |
| A run that ended stays as it is | `test_a_run_that_ended_stays_as_it_is` |
| Late results never replace newer ones | `test_a_late_result_never_replaces_a_newer_one` |
| The limit of attempts | `test_a_step_that_always_ends_the_engine_fails_in_the_end` |
| No repetition of outside effects | `test_a_step_with_outside_effects_is_not_repeated` |
| An outage of PostgreSQL | `test_an_outage_of_the_database`, `test_the_engine_reconnects_to_a_restarted_database` |
| A broken connection before and after the commit of a result | `test_the_connection_breaks_while_a_result_is_saved` |
| No part of a result after a rollback | `test_a_rollback_leaves_no_part_of_a_result` |
| Cancelling during recovery and during a renewal | `test_cancelling_at_the_same_time` |
| A lost attempt is noticed in a run that is never free | `test_a_lost_attempt_in_a_run_that_is_never_free`, `test_one_large_run_that_is_always_in_use` with 1, 2, 4 and 8 workers |
| A renewal, a result, a cancellation or a newer attempt while the recovery waits | `test_engine_contention.py` |
| Neither a run that stays locked nor new losses keep another run from its recovery | `test_a_run_that_stays_locked_does_not_hold_up_the_others`, `test_new_losses_do_not_keep_a_run_from_its_next_turn` |
| Outages, stolen leases and cancellations at random | `test_everything_at_once` |
| Killed and restarted container | `test_a_killed_engine_continues_after_a_restart` |

After every one of these, the tests also check the whole history: no gaps in the events, no step before its
dependencies, one accepted attempt for each finished step, no output without a success. They also send the saved events
to the core again, which has to arrive at exactly the saved state. A run with a crash
can be seen in the [demonstrations](../demonstrations/phase-1c.md).
