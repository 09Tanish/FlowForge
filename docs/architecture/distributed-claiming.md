# Distributed claiming

How several workers share the steps, and why none is executed twice because of it. The transaction itself is explained in
[task claiming](task-claiming.md). It is the same for one worker and for many. **No handler begins without a claim that PostgreSQL has
committed.**

```mermaid
sequenceDiagram
  participant R as Redis
  participant A as Worker A
  participant P as PostgreSQL
  participant B as Worker B
  R->>A: Step s, attempt 1
  R->>B: Step s, attempt 1 (a copy)
  A->>P: Lock the run, if s is ready and 1 is the next attempt
  B->>P: The same
  Note over P: B waits for the lock
  A->>P: StepStarted, lease for A, commit
  P-->>B: s is running
  A->>A: Execute
  B->>R: Acknowledge: refused as a duplicate
```

## What protects

| Rule | How |
| --- | --- |
| One claim at a time for each run | The row of the run is locked first, always |
| One claim for each attempt | The message names the attempt. It has to be the next one, before **and** after waiting for the lock. |
| One open attempt for each step | The core, and the index `uq_step_attempts_open` as a second protection |
| Execute only after the commit | The task is created after the transaction. If the answer is lost, it isn't created. |
| One accepted result | The core compares the attempt number, under the lock. The primary key of the outputs would refuse a second one too. |
| Acknowledge after the decision | Only when the claim is committed or finally refused |

## What a worker remembers

Each worker remembers the state of the runs that it works on, and others change them all the time. After locking a run, it asks for the
events since the one it remembers, **and lets the core apply them again**. It loads the whole state only if that isn't possible: see
[the remembered state](execution-engine.md#the-cache). PostgreSQL is asked in every transaction, so a wrong memory can't decide anything.

## Different situations

| Situation | What happens |
| --- | --- |
| Many workers get copies of the same message | One claim. The others are refused before they take the lock. |
| A fast and a slow worker | Each asks for as many messages as it has free places. The slow one asks less often. |
| A result arrives after another worker took over | Ignored, and logged as `Result ignored` with the reason `late` |
| A result arrives after the lease, but nobody took over | It counts. The work is done. |
| The run is cancelled while workers execute | Their results are ignored. At the next renewal the worker stops waiting. A handler that can't be stopped keeps its place until it ends. |
| The same worker starts again | It has a new ID, so it can't mistake old leases for its own |

## Workers that differ

During an update, or on purpose, workers may know different types of nodes or different messages.

**A type of node that this worker doesn't know.** Before the claim is saved, the worker looks whether it has a handler. If not, it asks the
[registry](worker-registry.md) whether any worker of the last 24 hours had one.

| Answer | What happens |
| --- | --- |
| Some worker had one | The claim isn't saved. The message isn't acknowledged, so Redis gives it to another worker after `ENGINE_REDELIVERY_SECONDS` (10). Counted as `claim_declined`. No attempt is used up. |
| None ever had one | The step is claimed and fails with `unsupported_node`, as in Phase 1. Waiting would never end. |

**A type that the whole release of this worker doesn't know**, as in an older worker during an update. Then it can't read the workflow at all. It logs
`This run can't be continued`, leaves the run alone for 60 seconds and acknowledges none of its messages, so they go to another worker in the same way. It
continues with other runs.

So a new worker should be started before the first run that needs it. If workers with different types are in use for good, each unsuitable
delivery costs up to 10 seconds. That is acceptable for an update. For groups of workers by type, see
[the alternatives](../decisions/0010-distributed-workers.md#alternatives).

**A message in a format that this worker doesn't know** is acknowledged and counted, as in milestone 2A. The step is still ready, and the dispatcher
sends it again after `ENGINE_RECONCILE_SECONDS`, until a worker understands it. Therefore
[workers are updated first](distributed-workers.md#updating-to-a-new-version).

**A lost attempt of a type that the orchestrator doesn't know** fails with `outcome_unknown`. Only a handler can say whether it may be
repeated. In milestone 2A such a step was repeated, which was wrong: it could have repeated effects outside.

## Proof

In `tests/integration/test_distributed_workers.py`:

| Claim | Test |
| --- | --- |
| Eight workers claim one step at the same time, one succeeds | `test_many_claims_of_the_same_step` |
| Copies of every message reach several workers | `test_copies_of_every_message_reach_several_workers` |
| A late result changes nothing | `test_a_result_that_arrives_after_another_worker_took_over` |
| Cancelling while many workers execute | `test_cancelling_while_many_workers_execute` |
| A step waits for a worker that knows its type | `test_a_step_waits_for_a_worker_that_knows_its_type` |
| An older worker doesn't disturb a run that it can't read | `test_an_older_worker_leaves_runs_alone_that_it_cannot_read` |
| Messages of another release | `test_messages_of_another_release` |
| Different speeds | `test_a_slow_worker_does_not_hold_up_a_fast_one` |

`test_an_orchestrator_that_does_not_know_the_node_does_not_repeat_it` is in `test_distributed_recovery.py`.
