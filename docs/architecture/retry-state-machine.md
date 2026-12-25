# Retries: states and counters

**Built, and switched off.** The state `reused` belongs to [recovery runs](linked-recovery.md), which exist since 2C.4. The rules are in `states.py` and `planning.py`, and since milestone 2C.2
the engine [saves and executes](retry-scheduling.md) them. Only a workflow in format 2 can have waiting steps, and none can be created until [the
switch](phase-2c-readiness.md#the-switch) is opened. The reasons and alternatives are in [decision
0011](../decisions/0011-retries-and-terminal-failures.md), R-1 and R-5.

## Words

| Word | Meaning | Where it is saved |
| --- | --- | --- |
| **Step** | One node in one run, however often it is started | `steps`: run ID and node ID |
| **Attempt** | One start of a step. The numbers are 1, 2, 3 and are never used again. | `steps.attempt` has the last one, `step_attempts` has a row for each |
| **Reported failure** | The worker says that the attempt failed | The attempt, with its code |
| **Retry** | One more attempt after a reported failure | `steps.retries` counts them |
| **Lost attempt** | The lease ended, and nobody reported anything | The attempt, with the outcome `lost` |
| **Recovery start** | One more attempt after a lost one | Not saved, because it follows from the others |
| **Failed for good** | There is no further attempt. This is what "failed" means today. | Step `failed`, with a reason |
| **Recovery run** | A *new run* that continues one that ended | `runs.recovers_run_id`: see [recovery runs](dead-letter-management.md#recovery-runs) |

## States of a step

New are the states `waiting` and `reused`, and the changes that the table below marks as new.

```mermaid
stateDiagram-v2
  [*] --> Pending
  [*] --> Reused: taken over from the run before
  Pending --> Ready: its inputs arrived
  Pending --> Skipped: no active path leads to it
  Pending --> Cancelled
  Ready --> Running: a worker starts it
  Ready --> Cancelled
  Running --> Succeeded
  Running --> Waiting: temporary failure, and a retry is left
  Running --> Failed: any other failure, or no retry is left
  Running --> Ready: its worker disappeared
  Running --> Cancelled
  Waiting --> Ready: the saved time has come
  Waiting --> Cancelled: run cancelled, deadline passed, or another step failed for good
  Succeeded --> [*]
  Failed --> [*]
  Reused --> [*]
  Skipped --> [*]
  Cancelled --> [*]
```

| From | To | When | New |
| --- | --- | --- | --- |
| Pending | Ready, Skipped | Every step before it ended | |
| Ready | Running | `StepStarted` with the next number | |
| Running | Succeeded | `StepSucceeded` | |
| **Running** | **Waiting** | `StepRetryScheduled`. `retries` grows by one, and `retry_at` is saved. | Yes |
| **Waiting** | **Ready** | `StepRetryDue`. `retry_at` is emptied. | Yes |
| **Waiting** | **Cancelled** | `CancelRun`, `RunExpired`, or another step failed for good | Yes |
| Running | Failed | `StepFailed`: there is no further attempt | |
| Running | Ready | `StepLost` | |
| Pending, Ready | Cancelled | As today, and also `RunExpired` | |
| Running | Cancelled | `CancelRun`, and also `RunExpired` | |

`waiting` never goes straight to `running`, `succeeded` or `failed`. **Succeeded, Failed, Reused, Skipped and Cancelled are terminal, and nothing
leaves them.** A retry doesn't break that rule, because it happens before the step has ended.

A run gets no new state. It has one new way to end:

| From | To | When | New |
| --- | --- | --- | --- |
| Pending | Running, Cancelled | As today | |
| Running | Succeeded, Failed, Cancelled | As today | |
| **Running** | **Failed** | `RunExpired`: its deadline has passed | Yes |

## Every event in every state

`test_waiting.py` has the same table a second time and checks each cell. It is about the **last attempt** of a step. An event that is ignored or refused changes nothing
and writes nothing.

| State | Next start | Same start again | Success | Failure for good | Retry scheduled | Retry due | Lost |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Pending, Skipped, Reused | Refused | Refused | Refused | Refused | Refused | Refused | Refused |
| Ready, never started | **→ running** | Refused | Refused | Refused | Refused | Refused | Refused |
| Ready, started before | **→ running** | Late | Late | Late | Late | Duplicate | Duplicate |
| Running | Refused | Duplicate | **→ succeeded** | **→ failed** | **→ waiting** | Late | **→ ready** |
| Waiting | Refused | Late | Contradiction | Contradiction | Duplicate | **→ ready** | Late |
| Succeeded | Refused | Late | Duplicate | Contradiction | Contradiction | Late | Late |
| Failed | Refused | Late | Contradiction | Duplicate | Contradiction | Late | Late |
| Cancelled | Refused | Late | Late | Late | Late | Late | Late |

- **An event about an earlier attempt is always late**, whatever it says. One about an attempt that never was is refused.
- **Late** and **duplicate** are ignored in silence. A **contradiction** is an error (`conflicting_result`): one attempt can't report a failure and
  then a success. **Refused** is an error, too.
- The same success twice is a duplicate only if it used the same output ports.
- If another step has already failed for good, a retry can't be scheduled any more, and a lost attempt is cancelled instead of repeated.

| Event for the run | Pending | Running | Succeeded, Failed | Cancelled |
| --- | --- | --- | --- | --- |
| `StartRun` | → running | Duplicate | Duplicate | Late |
| `CancelRun` | → cancelled | → cancelled | Late | Duplicate |
| `RunExpired` | Late | → failed | Late | Late |

## What waiting means for everything else

| Question | Answer |
| --- | --- |
| When may the retry start? | When `retry_at` isn't later than the clock of PostgreSQL and the run is still `running` |
| What about the steps after it? | They stay `pending`, because it hasn't ended. No new rule is needed. A merge waits for it as for a step that is running. |
| What about independent branches? | They continue |
| What is the state of the run? | `running`. If nothing else is ready or in progress, it is also [parked](retry-scheduling.md#parked-runs). |
| What if another step fails for good? | Waiting steps are cancelled at once, like pending and ready ones. Steps in progress may finish. When the last has ended, the run is `failed`. |
| What if a step in progress then reports a temporary failure? | It isn't tried again: reason `run_already_failed` |
| What if several steps wait? | Each has its own time |
| What if the run is cancelled? | Waiting steps are cancelled in the same transaction. No message has to be removed and no timer stopped, because there is none. This works without an orchestrator, a worker or the definition, as today. |
| What if the retry becomes due at the same moment? | The lock on the run decides. Either the step was made ready and is then cancelled, or it was cancelled and there is nothing left to wake. |

## Waking

`wake` gets the saved times, the time now and the deadline of the run. It makes all due steps ready in one decision.

| Situation | Result |
| --- | --- |
| A microsecond before the time | Nothing |
| **Exactly at the time**, or later | The step is ready |
| The step isn't waiting any more | Left out. So waking twice does no harm. |
| The run has ended | Nothing, because its steps don't wait any more |
| **The deadline has come as well** | Nothing. The deadline wins, even if nobody has ended the run yet. |

## Deadlines

> deadline = start of the run + `deadline_seconds`. It has come when `deadline ≤ now`, so the moment itself is already too late.

`expire` ends the run. Example: a run starts at 12:00:00 with `deadline_seconds: 3600`.

| Time | What happens | Result |
| --- | --- | --- |
| 12:59:59.999999 | A retry becomes due | The step is ready |
| 13:00:00 | A retry becomes due | It isn't woken. The run has failed with `deadline_exceeded`, and the step is cancelled. |
| 13:00:00 | A step is in progress | It is cancelled, and its result will be late. What it did outside can't be undone. |
| 13:00:02 | A worker reports success, and the orchestrator hasn't ended the run yet | **Accepted.** It was recorded first. If it was the last step, the run has succeeded. |
| 13:00:02 | A worker reports a failure, and the orchestrator hasn't ended the run yet | It counts as usual: for good, or a retry is planned. The next check ends the run anyway. |
| 13:00:05 | Someone cancels the run after it was ended | Late. It stays failed. |

**Which end wins?** The first one that is recorded while the run is locked. Nothing replaces it afterwards:

| First | Second | The run is |
| --- | --- | --- |
| Deadline | Cancellation, or the result of the last step | `failed`, with `deadline_exceeded` |
| Cancellation | Deadline, or the result of the last step | `cancelled` |
| Result of the last step | Deadline or cancellation | `succeeded` or `failed`, as the steps say |
| Failure for good, and other steps are still in progress | Deadline | `failed`. The steps in progress are cancelled instead of finishing. |

If one process sees both a due retry and the deadline, the deadline comes first. A retry isn't refused because it would come after the deadline: R-4
says that it is simply cut off. `is_over(deadline, moment)` tells a caller whether a planned attempt will never start, for example to show it.

## After a restart

Nothing has to be restored. The time is in PostgreSQL, and an orchestrator that becomes active asks for due steps in its first round. What became due
while no orchestrator was active is overdue then and starts at once. The check of unfinished runs (`recover`) leaves waiting steps alone.

## Repeated and late reports about retries

| What arrives | Result |
| --- | --- |
| A worker reports the same failure twice, because the first answer got lost | Duplicate. The time that was saved first counts. Nobody draws a second random number. |
| The same report after the step was made ready, or started again | Late |
| Two orchestrators wake the same step | The second finds it `ready` (duplicate) or already running (late) |
| A success of an attempt that was lost before | Late, also while the step is waiting: its number is older |
| A success of the attempt that had reported the failure | Contradiction. The step goes on waiting. |

## Counters

Two numbers belong to each step. `count_attempts` calculates everything else. They are saved by the same statement that saves the event:

- `attempt`: how often it was started
- `retries`: how many reported failures were followed by another attempt

The rest follows from them:

| | Formula |
| --- | --- |
| Starts | 1 + retries + recovery starts |
| Reported failures | retries, and one more if the step has failed because of a report |
| Lost attempts, when nothing is in progress and the step hasn't ended | attempt − retries |
| Lost attempts, while one is running | attempt − retries − 1 |

**The rule for a reported failure:** one more attempt if `retries` is below `max_retries` of the policy, and the [other
conditions](retry-policy.md#the-decision-step-by-step) are met.

**The rule for a lost attempt:** one more attempt if `attempt − retries` is below `ENGINE_MAX_ATTEMPTS` (3). Without retries this is exactly today's
rule. A step that isn't repeatable is never started again after a loss.

### The most starts that are possible

> **max_retries + ENGINE_MAX_ATTEMPTS**. With the default of 3 and the largest policy: 10 + 3 = **13**.

Each start after the first follows either a retry, of which there are at most `max_retries`, or a lost attempt that wasn't the last allowed one, of
which there are at most 2. So there are at most 1 + `max_retries` + 2. **Neither number is ever reset**, not by a success of another step, a restart
or a change of the kind of problem. So failures and crashes in turn can't go on for ever.

### Worked examples

All with `max_retries: 3` and a repeatable node. Tests check the same sequences.

**Two failures, then success**

| Start | What happens | Failures reported | Retries | Lost | Afterwards |
| --- | --- | --- | --- | --- | --- |
| 1 | Reports `service_failed` | 1 | 1 | 0 | Waiting |
| 2 | Reports `service_failed` | 2 | 2 | 0 | Waiting |
| 3 | Success | 2 | 2 | 0 | **Succeeded** |

**Failures and crashes in turn**

| Start | What happens | Failures reported | Retries | Lost | Afterwards |
| --- | --- | --- | --- | --- | --- |
| 1 | Reports `service_failed` | 1 | 1 | 0 | Waiting |
| 2 | Its worker disappears | 1 | 1 | 1 | Ready at once |
| 3 | Reports `service_failed` | 2 | 2 | 1 | Waiting |
| 4 | Its worker disappears | 2 | 2 | 2 | Ready at once |
| 5 | Reports `service_failed` | 3 | 3 | 2 | Waiting |
| 6 | Its worker disappears | 3 | 3 | 3 | **Failed**: `losses_exhausted` |

If the sixth attempt reports a failure instead, the step fails with `retries_exhausted`. There is no seventh in either case.

**The limits don't influence each other**

| What happens again and again | Starts | Ends with |
| --- | --- | --- |
| Reported failures only | 4 | `retries_exhausted` |
| Crashes only, as today | 3 | `losses_exhausted` |
| Two crashes, then failures | 6 | `retries_exhausted` |
| Three failures, then crashes | 6 | `losses_exhausted` |
| No policy, and one failure | 1 | `not_in_policy` |
| A node with effects, and one timeout | 1 | `outcome_unknown` |

## Who supplies what

The core has no clock and no random numbers, so it gets both: see `decide_failure`, `decide_loss`, `wake`, `expire` and `deadline_of`. The same
arguments always give the same answer.

| The core decides | The worker or orchestrator supplies |
| --- | --- |
| Whether there is one more attempt, or the reason why not | The code, and how long ago the first attempt began, by the clock of PostgreSQL |
| How long the delay is | A random number between 0 and 1 |
| What changes in the run | The event and the number of the attempt |
| Whether the run is [parked](retry-scheduling.md#parked-runs) | |

The time itself is written by PostgreSQL: `retry_at = clock_timestamp() + delay`.
