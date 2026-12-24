# Worker heartbeats

A worker has two signs of life. **They look similar, and they mean different things.**

| | Heartbeat | Lease |
| --- | --- | --- |
| Belongs to | The process | One attempt of one step |
| Says | "I am here, and this is what I do" | "This attempt is mine until then" |
| Where | `workers.expires_at` | `step_attempts.lease_expires_at` |
| Repeated | Every 5 seconds | Every 10 seconds |
| Ends after | 15 seconds | 30 seconds |
| When it ends | People see `offline` | **The orchestrator gives up the attempt** |
| Page | [Worker registry](worker-registry.md) | [Execution leases](execution-leases.md) |

**A missed heartbeat never repeats a step.** No code that recovers steps reads the table `workers`. That is principle P2-6 of
[0009](../decisions/0009-redis-delivery.md).

## Why they are separate

It would be simple to say: this worker is silent, so give all of its steps to others. It would also be wrong. A heartbeat can be missing because

- the report was refused or held up, while the steps go on,
- all connections were in use at that moment,
- the process was busy for a moment.

If the steps were given to others, they would be executed twice without any need, and steps with effects outside FlowForge would fail with
`outcome_unknown`. A lease is about exactly one attempt. It is renewed only by the process that really executes it, and it is checked under the same
lock under which results are saved.

## Four cases

| Heartbeats | Leases | What happened | What FlowForge does |
| --- | --- | --- | --- |
| Arrive | Renewed | Everything is well | Nothing |
| **Missing** | **Renewed** | Reports don't get through | Shows the worker as offline. **Its steps stay its own.** Results count. |
| Arrive | Over | One step was given up, for example because a renewal failed | Another worker repeats the step. The worker stays healthy. |
| Missing | Over | The worker is gone, or can't reach PostgreSQL | Shows it as offline, and repeats its steps when each lease ends |

The second case is the important one. A test makes it happen: a worker reports so rarely that it counts as silent while it executes a step. It is
shown as offline, another worker is ready to take over, and still the step isn't repeated and its result counts.

## Choosing the interval

`ENGINE_HEARTBEAT_SECONDS` decides how quickly people see that a worker is gone, and nothing else. After three missed reports it counts
as offline. Each report is one small transaction. With 5 seconds and 8 workers, that is 1.6 transactions per second.

How quickly work continues after a crash depends on `ENGINE_LEASE_SECONDS` alone.

## Proof

| Claim | Test |
| --- | --- |
| A worker without heartbeats keeps its step | `test_a_worker_that_does_not_report_keeps_its_step` in `test_distributed_recovery.py` |
| A worker that reports again is shown again | `test_a_worker_that_was_only_slow_comes_back` in `test_worker_registry.py` |
| Without the table everything else works | `test_the_work_goes_on_when_nobody_can_report` in `test_worker_registry.py` |
