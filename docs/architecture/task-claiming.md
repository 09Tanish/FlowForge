# Task claiming

A message from Redis names a step. This is how the worker reserves it in PostgreSQL, or finds out that the message is
out of date. The code is `Worker.claim` in
`services/engine/flowforge_engine/worker.py`.

## One claim, one transaction

1. Lock the run of the message and set its `claimed_at`, but only if the run is `running`, the step is `ready` and the attempt is
   the next one. Otherwise [refuse the message](message-contracts.md#why-the-attempt-number). All of this is one statement, so a
   copy costs neither the lock nor the state of the run.
2. Load the state, or bring the [remembered one](execution-engine.md#the-cache) up to date.
3. If this worker has no handler for the type of node, [leave the step to another one](distributed-claiming.md#workers-that-differ).
4. Look at the step again, because it may have changed while the claim waited for the lock. A refusal changes nothing.
5. Send `StepStarted` to the core. Save the step as `running`, the attempt with its [lease](execution-leases.md), and the
   event.
6. Commit. **Only then may the node be executed**, and the message be [acknowledged](consumer-groups.md#when-a-message-is-acknowledged).

If anything fails before the commit, nothing happened, and the step is still ready. If the answer to the commit is lost, the
step isn't executed. The next try with the same message finds out what happened.

## Several steps of one run

A worker with several free places takes the next messages **together**, as long as they belong to the same run. One transaction then claims all of
them, so a large run is locked less often. Results are the same: while one waits for the lock on the run, others of the same worker and run
[join it](transaction-boundaries.md#several-results-in-one-transaction). Only both together gain something: [45 % and more](../benchmarks/phase-2d3.md) for one large run.

- Messages are used in their order. The first message of another run ends the group, so no run is put off. A group has at most as many steps as the worker has free places (4).
- **All or none.** If one of the steps isn't as its message says, nothing is claimed, and each message is considered alone, with the rules above.
- Each step keeps an attempt, an event and a lease of its own. A crash after the commit loses up to 4 attempts instead of one at a time. They are [recovered](crash-recovery.md) like any other.

## Order and fairness

The [dispatcher](dispatch-reconciliation.md#which-steps-first) decides about the order when it sends. It takes runs by `claimed_at`,
those never claimed first, then by age, and counts what each run already has in Redis. Retries and other steps take turns. Each claim moves its run to the end of
the line. A run with 10,000 steps therefore can't delay one with three: they take turns. Tests check this.

Within a run the order is always the same: the smallest node ID among the ready steps. The order between steps
that don't depend on each other isn't a promise, because they may be executed at the same time.

## Why no step is claimed twice

| Protection | Against |
| --- | --- |
| The lock on the run | Two decisions at once. Whoever comes second sees what the first one saved. |
| The attempt number in the message | Copies, and messages about earlier attempts |
| The core | `StepStarted` is only accepted for a ready step and the next attempt number |
| Unique index `uq_step_attempts_open` | At most one open attempt for each step, even if the code were wrong |

Tests run several workers and then check that every step was executed once. What changes with several workers is in
[distributed claiming](distributed-claiming.md).

## Lock order

The **run is always locked first**, then its steps and attempts. A transaction never waits for a second run. Renewing a lease
locks one attempt and nothing else. So no two transactions can wait for each other.

## Queries stay fast

| Query | Index |
| --- | --- |
| What to send next | `ix_runs_claim`, only running runs, `ix_steps_claim`, only ready steps, and `ix_steps_ready`, only those of them that were sent |
| The run and the steps of a message | Primary keys |
| Next pending run | `ix_runs_state_created_at_id` |
| Due retries, and runs whose deadline has come | `ix_steps_retry_at`, only waiting steps, and `ix_runs_deadline`, only running runs |
| Expired leases | `ix_step_attempts_lease`, only open attempts |

These indexes contain only what is in progress, except the second one, which also serves the `state` filter of the
run list. Finished runs don't slow down claiming.
