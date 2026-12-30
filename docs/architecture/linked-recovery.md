# Linked recovery

How a run that failed or was cancelled is continued. Built in milestone 2C.4 and **[switched off](phase-2c-readiness.md#the-switch)**. The rules were decided in
[0011](../decisions/0011-retries-and-terminal-failures.md), R-8 and R-10. Requests and answers are in the [API](../api/recovery.md), the links between runs in [lineage](recovery-lineage.md), and
effects outside in [safety](recovery-safety.md).

A run that has ended is never opened again. A recovery is a **new run** that takes over what succeeded and executes the rest.

```mermaid
flowchart LR
  person([Person]) -->|"POST /runs/A/recovery"| api[API]
  api -->|"asks what follows for each step"| core["continue_run<br/>in the core"]
  api -->|"one transaction"| db[(PostgreSQL)]
  db -->|"pending run B"| orch[Orchestrator]
  orch -->|"ready steps"| redis[(Redis)]
  redis --> worker[Worker]
  worker -->|"reads results of A,<br/>saves results of B"| db
```

Only the creation is new. From then on, B is a normal run: the same orchestrator, the same delivery, claims, leases, retries and cancellation. There is no second state machine.

## What becomes of each step

| In the old run | In the new run |
| --- | --- |
| Succeeded | `reused`. It isn't executed, and its result stays where it is. |
| `reused` | `reused`, still from the run that really has the result |
| Skipped | `skipped`. The condition before it is reused, so the decision is the same. |
| Failed, cancelled | `pending`. It begins again with attempt 1 and all retries. |

All of this is saved together with the new run, before it starts. So a run that is cancelled at once has no gap: its reused and skipped steps stay what they are, and the others become
`cancelled`.

## How a run is created

One transaction with 14 statements, however large the run is:

1. Lock the workflow against archiving, shared with other readers. The old run isn't locked, because it never changes.
2. If a run continues it already, answer with that one.
3. Check the state, the workflow, the switch, the workers and the version.
4. Load the states of the steps, and which outputs exist. **Not their data.**
5. Let the core check the state, find what is in doubt, and decide about each step.
6. Insert the run. A unique index allows one for each old run: another request waits here, inserts nothing, and answers with the run of the first one.
7. Insert the steps and the event `run_created`.

If anything fails, nothing is left. If only the answer gets lost, the next request gets the same run.

## Results are referenced, not copied

A reused step has no attempt and no output of its own. `steps.reused_from_run_id` says where they are. When a worker loads the inputs of a step, it joins the outputs of that run.

```mermaid
erDiagram
  runs ||--o| runs : "recovers_run_id (at most one)"
  runs ||--o{ runs : "origin_run_id"
  runs ||--|{ steps : has
  steps ||--o{ steps : "reused_from_run_id, node_id"
  steps ||--o{ step_outputs : "has, unless reused"
```

- The reference always leads **directly** to the run with the result. So a chain of 1,000 runs is as fast as one of two, and nothing follows links one by one.
- It is a foreign key without `CASCADE`. PostgreSQL refuses to delete a result that another run needs.
- The **input** of the run is copied. It has at most 1 MiB, and every run is complete without looking at another one.

## When a result may be reused

| Condition | What ensures it |
| --- | --- |
| It was accepted | Late results are never saved |
| Same version of the workflow | It is copied from the old run. A trigger refuses anything else, and the core compares it again. |
| Same input | It is copied within PostgreSQL |
| Same version of the type of node | The version of the workflow names it, and [its meaning never changes](node-contracts.md) |
| Everything before it is taken over, too | The core checks the saved state against the workflow before anything is created |
| The result still exists | Checked for each step whose successors aren't all skipped, then by the foreign key |

If something is missing or contradicts the workflow, the answer is `409 run_not_recoverable`, and the details are in the log. Nothing is replaced silently.

**A limit of that check:** FlowForge saves which outputs exist, not which ones a node wanted to send. If a node sent nothing at all, and the run ended before the steps after it were skipped, that looks the
same as a lost result, so it is refused. If one of several outputs of a node had disappeared, it wouldn't be noticed. FlowForge deletes [whole chains](retention.md) only.

**A reused result is as old as the run it comes from.** A price, a time, a token or a list that was loaded then isn't loaded again. Whoever needs fresh data starts a normal run.

## Old processes

An orchestrator or worker of 2C.1 to 2C.3 knows the state `reused`, but not where the result is. It would find no output, skip everything after it and **call the run a success**. That was found while
building 2C.4, and is prevented twice:

- Workers report in the registry whether they can execute recovery runs (`workers.recovers_runs`). While one can't, `POST` answers `409 workers_outdated`.
- A trigger refuses to let a recovery run start, continue or succeed on a connection that hasn't said that it knows them. It covers orchestrators, which aren't in the registry, and workers that are
  started later. The run waits and nothing is lost.

An engine of 2B doesn't know the state at all and leaves such runs alone.

## Proof

| Claim | Test in `test_recovery_runs.py` unless another file is named |
| --- | --- |
| Only the rest is executed, and the old run doesn't change | `test_only_what_did_not_succeed_is_executed` |
| Path of a condition, parallel branches | `test_the_chosen_path_stays`, `test_parallel_branches_that_succeeded_are_reused` |
| Attempts, retries and the deadline begin anew | `test_attempts_and_retries_begin_anew`, `test_a_deadline_begins_anew` |
| Cancelled at once | `test_a_recovery_run_that_is_cancelled_at_once` |
| Random workflows end like a run without failures | `test_random_workflows` |
| Damaged or missing data | `test_a_run_whose_data_is_damaged`, `test_a_result_of_a_run_further_back_is_missing` |
| One run for 2, 10 and 100 requests | `test_many_requests_create_one_run` |
| Archiving, cancelling, two orchestrators | `test_a_workflow_that_is_being_archived`, `test_continuing_and_cancelling_at_the_same_time`, `test_two_orchestrators` |
| Failure in the middle, connection lost before and after the commit | `test_a_failure_while_creating_leaves_no_trace`, `test_the_connection_is_lost` |
| Old engines | `test_an_engine_that_does_not_know_recovery_runs` |
| Crashes, Redis, several processes | `test_distributed_recovery_runs.py` |
