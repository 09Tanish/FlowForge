# Worker registry

The table `workers` says which workers there are, how much they can do and how they ended. **It is information for people and for
planning. It never decides whether an attempt is lost.** The code is `services/engine/flowforge_engine/registry.py`.

## A row

| Column | Meaning |
| --- | --- |
| `id` | Random, new for each start. The same as `lease_owner` in `step_attempts` and as the consumer in Redis. |
| `name` | Where it runs: `ENGINE_WORKER_NAME`, or the host name, which is the ID of the container in Docker |
| `version` | The version of FlowForge |
| `node_types` | What it can execute, such as `core.merge@1` |
| `schema_versions` | The workflow [formats](workflow-versioning.md) that it can read. A worker from before milestone 2C.2 doesn't report it and counts as `{1}`. As long as such a worker isn't offline, the API [refuses](phase-2c-readiness.md#the-switch) to publish or start anything in format 2. |
| `recovers_runs` | Whether it can execute [recovery runs](linked-recovery.md#old-processes). A worker from before 2C.4 doesn't report it and counts as false. The API refuses to continue any run meanwhile. |
| `capacity` | Steps at the same time |
| `busy` | Places in use, also by handlers that nobody waits for any more |
| `state` | See below |
| `ended` | How it went offline: `stopped`, or `silent`. Otherwise null. |
| `counts` | What it has counted since its start, such as refused claims |
| `started_at`, `heartbeat_at` | When it started, and when it reported last |
| `expires_at` | From then on it counts as offline, whatever the state says |

All times come from the clock of PostgreSQL. A row has no address, no user and nothing about workflows.

## States

```mermaid
stateDiagram-v2
  [*] --> starting: first report
  starting --> healthy: the queue can be read
  healthy --> draining: told to stop
  starting --> draining: told to stop
  draining --> offline: goodbye, "stopped"
  starting --> offline: no report for 15 s, "silent"
  healthy --> offline: no report for 15 s, "silent"
  draining --> offline: no report for 15 s, "silent"
  offline --> healthy: a silent one reports again
  offline --> [*]: forgotten after a day
```

| State | Meaning |
| --- | --- |
| `starting` | The process runs, but hasn't reached the queue in Redis. The orchestrator creates it. So without Redis or an orchestrator, a worker stays here. |
| `healthy` | It takes steps |
| `draining` | It finishes its steps and takes no new ones |
| `offline` | It said goodbye (`stopped`), or its reports stopped (`silent`) |

**`stopped` and `silent` are how a graceful stop differs from a forced one.** A killed process can't say goodbye. A process that can't reach
PostgreSQL can't either, and is shown as silent although it may still work.

## Who writes

| Who | When | What |
| --- | --- | --- |
| The worker | Every `ENGINE_HEARTBEAT_SECONDS` (5), and at once when its state changes | One statement for its own row: insert, or update |
| The orchestrator | About as often | Marks rows that have expired as `silent`, and writes `worker_silent` to the log as a warning. Deletes those that have been offline for a day. |

A report can't bring back a worker that said goodbye, for example because it was held up on its way. It does bring back a silent one, because
that one was wrongly believed to be gone.

**The reader doesn't depend on the orchestrator.** The [operational API](../api/operations.md) compares `expires_at` with the clock itself, so
a killed worker is shown as offline even if no orchestrator runs.

## A restart

A worker that starts again is a new row with a new ID, also if it has the same name, as after `docker compose restart worker`. It
doesn't take over leases of the old one: nobody can know whether the old process has really ended. The old row stays for a day as
`stopped` or `silent`.

## If the registry doesn't work

Every problem with it is logged once and ignored. A test removes the whole table while workers execute: all steps are executed. Only one
question needs it: whether [another worker knows a type of node](distributed-claiming.md#workers-that-differ).

## After an outage of PostgreSQL

Nobody can report during an outage. If it lasts longer than 15 seconds, all workers are shown as silent until each has reported again, which takes at
most one interval. The orchestrator may log them as silent once. This has no consequence.

## Proof

In `tests/integration/test_worker_registry.py`:

| Claim | Test |
| --- | --- |
| Every state from start to end | `test_a_worker_from_its_start_to_its_end` |
| A restarted worker is another one | `test_a_restarted_worker_is_another_one` |
| A killed worker is offline, also without an orchestrator | `test_a_killed_worker_is_shown_as_offline_even_without_an_orchestrator` |
| A silent one comes back, a stopped one doesn't | `test_a_worker_that_was_only_slow_comes_back`, `test_a_late_report_does_not_revive_a_worker_that_said_goodbye` |
| Old rows disappear | `test_workers_that_are_gone_for_long_are_forgotten` |
| The work goes on without the table | `test_the_work_goes_on_when_nobody_can_report` |
| Reports continue after an outage | `test_reports_continue_after_an_outage` |
