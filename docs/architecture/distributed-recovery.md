# Distributed recovery

What happens when workers, orchestrators, PostgreSQL or Redis disappear while several processes work. What a crash means for one step is in
[crash recovery](crash-recovery.md), and losses in Redis are in the [failure matrix of the delivery](delivery-failure-matrix.md). All
of this is tested with processes of the operating system that are ended with `SIGKILL`, or stopped and continued.

## The rule

**Only the lease decides whether an attempt is lost.** Not the heartbeat, not Redis, not the end of a connection. One place, the active
orchestrator, ends attempts whose lease is over, under the lock on the run. Whoever comes back later is recognised by the number of the attempt.

```mermaid
sequenceDiagram
  participant A as Worker A
  participant P as PostgreSQL
  participant O as Orchestrator
  participant B as Worker B
  A->>P: Claim, attempt 1, lease until 12:00:30
  Note over A: SIGKILL at 12:00:05
  Note over P: 12:00:20: A counts as offline. Nothing else happens.
  O->>P: 12:00:30: StepLost(attempt 1). Ready again.
  O->>B: Message about attempt 2, through Redis
  B->>P: Claim, attempt 2
  B->>P: StepSucceeded(attempt 2)
```

If the node isn't `repeatable`, the third arrow is `StepFailed` with `outcome_unknown` instead, and nobody repeats it.

## Failure matrix

| What happens | What is saved | How it continues | Test |
| --- | --- | --- | --- |
| A worker dies before its claim | Nothing | Redis gives the message to another worker after 10 s. Attempt 1. | `test_another_worker_continues[before claim]` |
| It dies right after the claim | Attempt 1 is open | The lease ends, attempt 2 on another worker | `[after claim]`, `[before acknowledging]` |
| It dies during execution | The same | The same. The node may have been executed twice. | `[during execution]` |
| It dies before the result is committed | The same, no part of the result | The same | `[before result]` |
| It dies after the result is committed | Everything | Others continue with the next steps | `[after result]` |
| The step has effects outside | Attempt 1 is open | It fails with `outcome_unknown`. Nobody repeats it. | `test_a_step_with_effects_is_not_repeated_by_another_worker` |
| The orchestrator doesn't know the type of node | The same | The same, because nobody can tell | `test_an_orchestrator_that_does_not_know_the_node_does_not_repeat_it` |
| A worker loses PostgreSQL for a moment | – | It keeps the result and saves it afterwards. No attempt is lost. | `test_a_worker_loses_postgresql_for_a_moment` |
| For longer than the lease | – | It gives its result up. Another worker repeats the step. | `test_a_worker_loses_postgresql_for_too_long` |
| One worker loses Redis | – | It finishes and saves its steps, and gets no new ones. The others do the rest. | `test_one_worker_loses_redis` |
| Its heartbeats are missing, its lease is valid | – | Nothing. [It keeps its step.](worker-heartbeats.md#four-cases) | `test_a_worker_that_does_not_report_keeps_its_step` |
| A frozen worker returns after another one took over | Attempt 2 | Its result is ignored | `test_a_result_that_arrives_after_another_worker_took_over` in `test_distributed_workers.py` |
| A worker or the orchestrator freezes, or loses its network, **in the middle of a transaction** | Nothing of this transaction | PostgreSQL [ends it](transaction-boundaries.md#when-a-transaction-doesnt-end) after 10 s. Until then, whoever needs the same run waits. | `test_a_process_that_freezes_with_locks_does_not_stop_the_others` |
| Several workers die together | Their attempts are open | Each lease ends, and the others repeat the steps | `test_several_workers_end_together` |
| All workers disappear, others come later | The same | Steps wait in PostgreSQL. New workers continue. | `test_all_workers_disappear_and_later_others_come` |
| It dies, freezes, stops or loses its leadership **while it waits for a busy run** | Attempt 1 is open | The next one finds the attempt again | `test_the_orchestrator_ends_while_its_recovery_waits` in `test_distributed_contention.py` |
| The orchestrator dies while workers continue | – | Workers finish what is in Redis. The next orchestrator sends the rest. | `test_the_orchestrator_restarts_while_workers_continue` |
| Everything dies at once, and one run is cancelled just before | – | All runs continue, except the cancelled one | `test_everything_ends_at_the_same_time` |
| Redis loses everything | – | [Everything ready is sent again](dispatch-reconciliation.md#loss-of-everything) | `test_redis_restarts_while_steps_are_sent` in `test_distributed_leadership.py` |

Unless another file is named, the tests are in `tests/integration/test_distributed_recovery.py`.

## What always holds

Every test checks each run at its end with `Runs.finish()`. It sends the saved events to the core again, which has to arrive at exactly the saved state,
and compares events, attempts and outputs.

| Requirement | Checked by |
| --- | --- |
| No accepted result disappears | The results before a crash are compared with those after it, with attempt and time |
| No ended run opens again, no cancelled one continues | `Runs.finish()`, and the state after everything restarted |
| No stale result replaces a newer one | The accepted attempt and its time stay the same |
| No second active claim | `uq_step_attempts_open`, and the number of executions for each worker |
| No run is stranded | Every run in every test has to end |
| Nothing with outside effects is repeated | `outcome_unknown`, and one execution |

## How long recovery takes

| What has to be noticed | After | Setting |
| --- | --- | --- |
| A message that a dead worker had received but not claimed | 10 s | `ENGINE_REDELIVERY_SECONDS` |
| A step that a dead worker executed | The rest of its lease: 20 to 30 s, and [a moment](crash-recovery.md#when-a-lost-attempt-is-noticed) until it is noticed | `ENGINE_LEASE_SECONDS` |
| A dead orchestrator, if a standby runs | 0.5 s | `ENGINE_POLL_SECONDS` |
| An orchestrator that can't be reached | 10 s | `ENGINE_LEADER_SECONDS` |
| Locks of a process that can't be reached | 10 s | `DATABASE_TIMEOUT_SECONDS` |

All other steps continue meanwhile. The [benchmark](../benchmarks/phase-2b.md#recovery) has measured times.

## What isn't promised

That a node is executed exactly once. A worker can die after a node has done something outside and before anybody knows. FlowForge accepts one result, and
repeats only nodes that say that repeating is harmless.
