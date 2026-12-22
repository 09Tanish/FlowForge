# Task claiming

How the worker reserves a step in PostgreSQL. The code is `Worker.claim` in
`services/engine/flowforge_engine/worker.py`.

## One claim, one transaction

1. Lock one run that is `running` and has a ready step: `FOR UPDATE SKIP LOCKED`. Set its `claimed_at`.
2. Take its ready step with the smallest node ID.
3. Load the state, or confirm the [remembered one](execution-engine.md#the-cache).
4. Send `StepStarted` to the core. Save the step as `running`, the attempt with its [lease](execution-leases.md), and the
   event.
5. Commit. **Only then may the node be executed.**

If anything fails before the commit, nothing happened, and the step is still ready.

## Order and fairness

Runs are taken by `claimed_at`, those never claimed first, then by age. Each claim moves its run to the end of the
line. A run with 10,000 steps therefore can't delay one with three: they take turns. A test checks this.

Within a run the order is always the same: the smallest node ID among the ready steps. The order between steps
that don't depend on each other isn't a promise, because they may be executed at the same time.

## Why no step is claimed twice

| Protection | Against |
| --- | --- |
| The lock on the run | Two decisions at once. `SKIP LOCKED` lets others take a different run instead of waiting. |
| The core | `StepStarted` is only accepted for a ready step and the next attempt number |
| Unique index `uq_step_attempts_open` | At most one open attempt for each step, even if the code were wrong |

A test runs several engines on many runs and then checks that every step was executed once.

## Lock order

The **run is always locked first**, then its steps and attempts. A transaction never locks two runs. Renewing a lease
locks one attempt and nothing else. So no two transactions can wait for each other.

## Queries stay fast

| Query | Index |
| --- | --- |
| Next run with a ready step | `ix_runs_claim`, only running runs, and `ix_steps_claim`, only ready steps |
| Next pending run | `ix_runs_state_created_at_id` |
| Expired leases | `ix_step_attempts_lease`, only open attempts |

These indexes contain only what is in progress, except the second one, which also serves the `state` filter of the
run list. Finished runs don't slow down claiming.
