# Database schema

Sixteen tables in PostgreSQL. The code is `packages/shared/flowforge_shared/tables.py`, and the migrations `0002`
to `0011` create it. A test compares every column, constraint and index of the two. The reasons are in
[decision 0007](../decisions/0007-persistence.md).

```mermaid
erDiagram
  workflows ||--o{ workflow_versions : "publishes"
  workflow_versions ||--o{ runs : "is executed by"
  runs ||--o| runs : "is continued by"
  runs ||--|{ steps : "has"
  steps ||--o{ steps : "is reused by"
  steps ||--o{ step_attempts : "is tried in"
  steps ||--o{ step_outputs : "produced"
  runs ||--|{ run_events : "recorded"
  steps |o--o{ run_events : "is named in"
  runs ||--o| run_reviews : "was looked at in"
  workflow_versions ||--o{ schedules : "is pinned by"
  schedules ||--o{ schedule_occurrences : "handled"
  runs |o--o| schedule_occurrences : "was created by"
  workflows ||--o{ webhooks : "is started by"
  users ||--o{ user_sessions : "signed in with"
  users |o--o{ audit_log : "did"

  workflows {
    uuid id PK
    json draft
    text name "generated from draft"
    int revision
    timestamptz created_at
    timestamptz updated_at
    timestamptz archived_at "null: active"
  }
  workflow_versions {
    uuid workflow_id PK, FK
    int version PK
    json definition "never changes"
    text name "generated from definition"
    timestamptz published_at
  }
  runs {
    uuid id PK
    uuid workflow_id FK
    int workflow_version FK
    text state
    json input
    text idempotency_key "null: a recovery run"
    uuid recovers_run_id FK "the run before"
    uuid origin_run_id FK "the first of the chain"
    timestamptz created_at
    timestamptz started_at
    timestamptz finished_at
    timestamptz claimed_at "null: never"
    boolean parked "only waits for a retry"
    timestamptz deadline_at "null: none"
    text error_code "null: no deadline passed"
  }
  steps {
    uuid run_id PK, FK
    text node_id PK
    text state
    int attempt
    timestamptz dispatched_at
    timestamptz ready_at
    smallint retries
    timestamptz retry_at "only while waiting"
    uuid reused_from_run_id FK "only if reused"
  }
  step_attempts {
    uuid run_id PK, FK
    text node_id PK, FK
    int attempt PK
    text outcome "null: open"
    timestamptz started_at
    timestamptz finished_at
    uuid lease_owner
    timestamptz lease_expires_at
    text error_code "null: no error"
    text final_reason "null: not final"
    text error_message
    uuid error_reference "null: not logged"
  }
  step_outputs {
    uuid run_id PK, FK
    text node_id PK, FK
    text port PK
    json data
  }
  run_events {
    uuid run_id PK, FK
    int sequence PK
    text type
    text node_id FK
    int attempt
    timestamptz occurred_at
  }
  run_reviews {
    uuid run_id PK, FK
    text status "no row: open"
    text note
    timestamptz updated_at
  }
  workers {
    uuid id PK
    text name
    text version
    text_array node_types
    int_array schema_versions "formats of workflows"
    boolean recovers_runs
    int capacity
    int busy
    text state
    text ended "null: not offline"
    json counts
    timestamptz started_at
    timestamptz heartbeat_at
    timestamptz expires_at
  }
```

`workers` has no foreign keys on purpose. Its `id` is the `lease_owner` of attempts, but a worker may be missing in the table and still hold a lease,
and old rows are deleted while the attempts stay.

## Which table is right?

Each fact has one home, so two tables can't disagree about it.

| Question | Only answered by |
| --- | --- |
| What does the draft contain? Which version comes next? | `workflows.draft` |
| What did a run execute? | `workflow_versions.definition` |
| What is the state of a run or step now? | `runs.state`, `steps.state`, `steps.attempt` |
| Which ports did a step use, and what did it send? | `step_outputs` |
| When did an attempt begin and end, and how? | `step_attempts` |
| In which order did things happen? | `run_events`. The core can derive the state from it, which is how a process [catches up](execution-engine.md#the-cache). If the two ever disagreed, `runs` and `steps` would count. |
| What did people do about a failure? | `run_reviews`. For people only: nothing is decided from it. |
| When does a workflow run by itself? | `schedules` |
| Who may sign in, and in which browsers did they? | `users`, `user_sessions` |
| Who changed what? | `audit_log` |
| Which times of a schedule were handled, and with what result? | `schedule_occurrences` |
| Which workers are there? | `workers`. For people only: nothing is decided from it, apart from [whether another worker knows a type of node](distributed-claiming.md#workers-that-differ). |

`workflows.name` and `workflow_versions.name` are generated columns: PostgreSQL copies them from the documents, so
lists don't read those.

## Tables

Columns can't be null unless the diagram or this text says so. Times have a time zone. Who writes a table
in which transaction is in [transaction boundaries](transaction-boundaries.md).

### `workflows`

A workflow and its one editable draft.

| | |
| --- | --- |
| Primary key | `id` |
| Checks | `draft_id`: the draft carries the ID of its row. `revision` is at least 1. |
| Index | `(created_at, id)` for the list |
| Written by | Create, update, publish, archive. One row each time, locked first. |
| Kept | For good. A workflow with a published version can't be deleted. |

`revision` goes up with every change and protects against lost updates: see
[workflow persistence](workflow-persistence.md).

### `workflow_versions`

Published versions. The trigger `workflow_versions_never_change` refuses every update, delete and truncate,
also by hand.

| | |
| --- | --- |
| Primary key | `(workflow_id, version)`, so a number can't be used twice |
| Foreign key | `workflow_id` → `workflows`, deletion refused |
| Checks | `version` is at least 1. `definition_identity`: the definition carries the ID and version of its row. |
| Written by | Publish |
| Kept | For good |

### `runs`

| | |
| --- | --- |
| Primary key | `id` |
| Foreign keys | `(workflow_id, workflow_version)` → `workflow_versions`, deletion refused. `recovers_run_id` and `origin_run_id` → `runs`, deletion refused. |
| Unique | `(workflow_id, idempotency_key)`: one run for each request, however often it is repeated. `recovers_run_id`: each run is continued once. |
| Checks | `state` is one of the core's run states. `finished_at` is set exactly when the run has ended. `parked`: only while it is running. `error_code`: only `deadline_exceeded`, and only if it has failed. `recovery`: both links and no key, or a key and no links. |
| Triggers | The [links](recovery-lineage.md#why-it-is-a-chain) lead to a run that has ended, and never change. Only an engine that [knows recovery runs](linked-recovery.md#old-processes) may execute one. |
| Indexes | `(created_at, id)`, `(workflow_id, created_at, id)` and `(state, created_at, id)` for the lists. `claim`: running runs that aren't parked, by the last claim. `deadline`: `deadline_at` of running runs. `failed`: `(finished_at, id)` of failed runs, for the [list of failures](../api/failures.md). `origin`: `(origin_run_id, created_at, id)` of recovery runs. `finished_at`: `(finished_at, id)` of ended runs, for the deletion. |
| Written by | Creating a run, every event that changes its state, and every claim |
| Kept | Until it is [old enough](retention.md), if that is switched on |

`started_at` and `finished_at` are null until then. `claimed_at` is when a step of the run was last claimed. It decides
[whose turn it is](task-claiming.md#order-and-fairness), and nothing else. `deadline_at` is null if the workflow has no [deadline](retry-scheduling.md#deadlines).
`emptied_at` is when an administrator [removed its input and outputs](retention.md#removing-the-data-of-one-run): only after the end.
`parked` is true while the run [only waits for a retry](retry-scheduling.md#parked-runs).

### `steps`

The current state of each node in a run. All rows exist from the start, so a missing one is an error.

| | |
| --- | --- |
| Primary key | `(run_id, node_id)` |
| Foreign keys | `run_id` → `runs`, deleted with the run. `(reused_from_run_id, node_id)` → `steps`, deletion refused. |
| Checks | `state` is one of the core's step states. `reused_from_run_id` is set exactly for `reused`. `attempt` isn't negative. `retries` isn't either, and is never more than `attempt`. `retry_at` is set exactly while the step is waiting. |
| Indexes | `claim`: ready steps by run and node. `ready`: `dispatched_at` of ready steps that were sent, for the [dispatcher](dispatch-reconciliation.md). `retry_at`: waiting steps, by their time. `reused_from`: reused steps by their source, only for its foreign key. |
| Written by | Creating a run, then only the steps that an event changes |
| Kept | As long as the run |

`dispatched_at` is when the step was last sent to a worker, and null if never. It is reset when a step
becomes ready again. A message in Redis is never
proof of anything, and neither is this column: it only says when to [send again](dispatch-reconciliation.md). There is no other table for sending, as 0003 decided.

`ready_at` is when the step last became ready, and null if it never was, or if that happened before migration `0004`. It is only shown: the oldest waiting
step in the [operations API](../api/operations.md), and delays in benchmarks.

`retries` counts the failures that were followed by [another attempt](retry-state-machine.md#counters), and `retry_at` is when the next one may start.

### `step_attempts`

| | |
| --- | --- |
| Primary key | `(run_id, node_id, attempt)` |
| Foreign key | `(run_id, node_id)` → `steps`, deleted with the run |
| Unique | `open`: at most one attempt without an outcome for each step |
| Checks | `attempt` is at least 1. `outcome` is succeeded, failed, retry_scheduled, lost or cancelled. `finished_at` is set exactly when there is an outcome. `error_code` is one of the core's codes, and is set together with a message exactly for failed and lost attempts and those with a planned retry. `final_reason` is one of the core's [reasons](retry-policy.md#the-decision-step-by-step), and only for failed attempts. |
| Indexes | `lease`: `lease_expires_at` of open attempts. `lost`: `finished_at` of lost attempts, to count those of the last day. `failed`: failed attempts by run and node. `failed_code`: failed attempts by code. Both are for the list of failures. The statistics `st_step_attempts_failure` tell PostgreSQL which codes and reasons [occur together](dead-letter-management.md#cost). |
| Written by | `StepStarted` adds a row. Renewals change `lease_expires_at`. The end of the attempt completes it. |
| Kept | As long as the run |

`final_reason` says why there was no further attempt. It is null for failures from before migration `0005`, because nobody knows it.

### `step_outputs`

What a successful step sent, one row for each port it used. **No row means the port wasn't used**, which is
different from the value `null`. The data is in its own table so that decisions can read which ports were used
without loading it.

| | |
| --- | --- |
| Primary key | `(run_id, node_id, port)`, so an accepted output can't be added twice |
| Foreign key | `(run_id, node_id)` → `steps`, deleted with the run |
| Written by | `StepSucceeded`, together with the new state |
| Kept | As long as the run |

### `run_events`

| | |
| --- | --- |
| Primary key | `(run_id, sequence)`. Numbers start at 1 without gaps, because the run is locked. |
| Foreign keys | `run_id` → `runs` and `(run_id, node_id)` → `steps`, deleted with the run |
| Checks | `type` is a known event. `step`: events about steps have a node and an attempt, others have neither. |
| Written by | Creating a run, and every accepted event. Ignored events aren't recorded. |
| Kept | As long as the run |

Events hold no data and no error text. `run_recovered` is the only type that isn't an event of the core: it records
that `recover` had to complete something after a restart.

### `run_reviews`

What people did about a [failed run](../api/failures.md#reviews). **No row means `open`**: nobody has looked at it.

| | |
| --- | --- |
| Primary key | `run_id`, so a run has at most one |
| Foreign key | `run_id` → `runs`, deleted with the run |
| Checks | `status` is investigating, resolved or ignored. `note` has at most 2,000 characters. |
| Written by | Only the API, when a person saves a review. The run isn't locked, because a failed run never changes. |
| Kept | As long as the run, or until it is set to `open` again |

That the run has failed is checked by the API, not by the table.

### `schedules`

When a [schedule](scheduling.md) runs a pinned version, with which input and rules.

| | |
| --- | --- |
| Primary key | `id` |
| Foreign key | `(workflow_id, workflow_version)` → `workflow_versions`, deletion refused |
| Checks | Exactly one of `cron` and `interval_seconds`, which is at least 60. `missed`, `overlap` and `paused_reason` are known values. `enabled` exactly without a `paused_reason`, and with a `next_at`. A deleted one isn't enabled. |
| Indexes | `due`: `next_at` of enabled schedules. `(created_at, id)` and `(workflow_id, created_at, id)` for the lists. |
| Written by | The API, and the scheduler, which locks the row first |
| Kept | For good. Deleting only sets `deleted_at`. |

### `schedule_occurrences`

| | |
| --- | --- |
| Primary key | `(schedule_id, due_at)`, so each time is handled once |
| Foreign keys | `schedule_id` → `schedules`, `run_id` → `runs`, both deleted with them |
| Checks | `outcome` is known. `run_id` exactly for `run_created`. `reason` exactly for `refused`. `missed` isn't negative. |
| Unique | `run_id` |
| Written by | Only the scheduler |
| Kept | As long as the run, or [90 days](retention.md) without one, if that is switched on |

### `credentials`

| | |
| --- | --- |
| Columns | `id`, `name`, `kind`, `header` (only `api_key`), `secret` (encrypted, erased when disabled), `allowed_hosts`, `created_at`, `updated_at`, `disabled_at` |
| Constraints | Known kinds. A header only for `api_key`. A secret exactly while it isn't disabled |
| Indexes | `(created_at, id)` for the list |

### `webhooks`

| | |
| --- | --- |
| Columns | `id`, `workflow_id`, `name`, `secret` (encrypted), `enabled`, `max_body_bytes`, `created_at`, `updated_at`, `last_received_at` |
| Foreign keys | `workflow_id` → `workflows`, restricted |
| Indexes | `(created_at, id)` for the list, `workflow_id` |

Deliveries have no table: each one is a run with the idempotency key `hook:<webhook>:<delivery>`.

### `users`, `user_sessions` and `audit_log`

[Who may sign in, and what they changed](security.md).

| | |
| --- | --- |
| Primary keys | `id`, in `audit_log` a number that grows |
| Foreign keys | `user_id` → `users`, which refuses to delete a user |
| Unique | `users.name`, in small letters |
| Checks | `role` is viewer, operator, editor or admin |
| Written by | Only the API, and its command `create-admin`. `audit_log` in the transaction of the change, so that neither exists without the other. |
| Kept | Users for good. [Sessions 30 days, the log 1 year](retention.md), if that is switched on. |

Passwords are saved only with scrypt, and tokens only as SHA-256.

### `workers`

The [registry](worker-registry.md) of the worker processes.

| | |
| --- | --- |
| Primary key | `id`, a random ID for each start of a process |
| Checks | `state` is starting, healthy, draining or offline. `ended` is stopped or silent, and set exactly when the worker is offline. `capacity` is at least 1, `busy` isn't negative. `schema_versions` are the workflow formats that it can read, `{1}` if it doesn't say so. `recovers_runs`: whether it can execute recovery runs, false if it doesn't say so. |
| Written by | Each worker writes its own row. The orchestrator marks those that stopped reporting. |
| Kept | One day after a worker went offline |

## Choices

- **`json`, not `jsonb`.** `jsonb` reorders keys and rewrites numbers: `1e23` would come back as a long
  integer, and `-0.0` as `0.0`. With `json` the canonical text of the core is kept exactly. The price is that
  searching inside documents is slow. Nothing does that.
- **Node IDs and ports are sorted by bytes** (`COLLATE "C"`), so the order never depends on the server's
  language.
- **Text with checks instead of enum types.** Adding a value to a check is one ordinary migration that can be
  undone.
- **IDs are random UUIDs.** They reveal neither how many workflows exist nor their order.

## Migrations

| | |
| --- | --- |
| `0001` | Empty baseline |
| `0002` | The seven tables. **Its downgrade deletes all workflows and runs.** |
| `0003` | Leases, errors, `claimed_at`, the names of versions, four indexes and `run_recovered`. Its downgrade keeps workflows, runs and results, and removes only these additions. |
| `0004` | `workers`, `steps.ready_at` and the index `lost`. Its downgrade removes exactly these, and changes no run. |
| `0005` | [Retries and deadlines](retry-scheduling.md#database): new columns, values and indexes. No existing row changes its contents. **Its downgrade refuses if anything of format 2 exists**, says what, and changes nothing. Otherwise it only loses the final reasons. |
| `0006` | `run_reviews`, three indexes and statistics for the [list of failures](../api/failures.md). No existing table gets a column. **Its downgrade refuses if there are reviews**, says how many, and changes nothing. |
| `0007` | [Recovery runs](recovery-lineage.md#migration-0007): links, the state `reused`, triggers. No existing row changes. **Its downgrade refuses if there are recovery runs**, says how many, and changes nothing. |
| `0008` | [Schedules](scheduling.md) and their occurrences. **Its downgrade refuses while there is a schedule.** |
| `0009` | [Credentials](../api/credentials.md) and [webhooks](../api/webhooks.md). **Its downgrade refuses while there is one.** |

Each upgrade runs in one transaction behind a lock, so it happens completely or not at all, and several at once
wait for each other. An upgrade from `0001` keeps other tables and data.
