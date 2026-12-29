# Runs API

General rules, such as pages and errors, are in [workflows](workflows.md#rules-for-every-request).

The API saves a run, and the [engine](../architecture/execution-engine.md) executes it. The answer to creating one doesn't
wait for that: read the run again to follow it.

| Request | Purpose | Success |
| --- | --- | --- |
| `POST /workflows/{id}/runs` | Create a run of a published version | 201, or 200 if it exists already |
| `GET /runs` | List runs, newest first. Filters: `workflow_id`, `state`. | 200 |
| `GET /runs/{id}` | Read a run with its input | 200 |
| `POST /runs/{id}/cancel` | End a run that is pending or running | 200 |
| `POST /runs/{id}/empty` | [Remove its input and outputs](#remove-the-data-of-a-run). Only administrators. | 200 |
| `GET /runs/{id}/steps` | List the state of each step, by node ID | 200 |
| `GET /runs/{id}/steps/{node_id}` | Read a step with its attempts, inputs and outputs | 200 |
| `GET /runs/{id}/steps/{node_id}/attempts` | List all attempts of a step, newest first | 200 |
| `GET /runs/{id}/events` | List what happened, oldest first | 200 |
| `GET /runs/{id}/timeline` | Where the time went, with the times of every attempt | 200 |

Failed runs also have [a list of their own](failures.md), with the reasons and reviews.

## Create a run

```bash
curl -i -X POST http://localhost:8000/api/v1/workflows/07cc7517-c933-4bb7-bca3-9c11115b7eba/runs \
  -H 'Content-Type: application/json' -H 'Idempotency-Key: order-1001' \
  -d '{"input": {"customer": "Ada"}}'
```

`201`, with `Location: /api/v1/runs/599bafdd-d833-487b-9719-7565231343e0`:

```json
{
  "id": "599bafdd-d833-487b-9719-7565231343e0",
  "workflow_id": "07cc7517-c933-4bb7-bca3-9c11115b7eba",
  "workflow_version": 1,
  "workflow_name": "Greeting",
  "state": "pending",
  "created_at": "2026-12-22T22:03:31.103404Z",
  "started_at": null,
  "finished_at": null,
  "deadline_at": null,
  "error_code": null,
  "trigger": "manual",
  "emptied_at": null,
  "step_counts": { "pending": 2 },
  "input": { "customer": "Ada" }
}
```

| Field | Meaning |
| --- | --- |
| `input` | A JSON object for the nodes that start the workflow. Empty if missing. Up to 1 MiB for the body. Don't put passwords in it. |
| `version` | A published version. The latest one if missing. |

### The key

`Idempotency-Key` is required: 1 to 200 visible ASCII characters without spaces, such as a UUID. Use a new one for
each run you want, and **the same one when you repeat a request** because no answer arrived.

- The same key and content give `200` and the existing run, even if a newer version has been published or the
  workflow has been archived since.
- The same key with other content gives `409 idempotency_key_reused`.
- A key belongs to one workflow, and is kept as long as the run.

## Look at a run

`workflow_name` is the name in the version that is executed. `step_counts` has only states that occur. `deadline_at` is when the run is ended, if its workflow has a
[deadline](../architecture/retry-scheduling.md#deadlines). `error_code` is `deadline_exceeded` if that happened. It is null if a step was the reason of the failure.
`trigger` says what created the run: `manual` (a request), `schedule`, `webhook` or `recovery`.

`GET /runs/{id}/steps` lists each step with its last attempt:

```json
{
  "items": [
    {
      "node_id": "amount",
      "name": "Read the amount",
      "type": "core.map_fields",
      "state": "succeeded",
      "attempt": 1,
      "retries": 0,
      "retry_at": null,
      "last_attempt": {
        "attempt": 1,
        "outcome": "succeeded",
        "started_at": "2026-12-22T22:53:25.979688Z",
        "finished_at": "2026-12-22T22:53:25.994311Z",
        "error": null,
        "reason": null
      }
    }
  ],
  "next_cursor": null
}
```

`attempt` is 0 and `last_attempt` is null until a step was started. `error` explains an attempt that failed or was
lost. Its codes are in [error handling](../architecture/error-handling.md#codes). `reason` says why a failed attempt wasn't followed by another one: see [the
reasons](../architecture/retry-policy.md#the-decision-step-by-step). It is null for failures from before milestone 2C.2.

A step with a [retry policy](../architecture/retry-policy.md) can also be `waiting`. Then `retry_at` is when it is tried again, `retries` counts the failures that
were followed by another attempt, and the outcome of the last attempt is `retry_scheduled`. That needs workflows in format 2, which are still [switched
off](../architecture/phase-2c-readiness.md#the-switch).

`GET /runs/{id}/steps/is_high` adds the data. Here for a step that failed:

```json
{
  "node_id": "is_high",
  "name": "Above 1000?",
  "type": "core.condition",
  "state": "failed",
  "attempt": 1,
  "retries": 0,
  "retry_at": null,
  "last_attempt": { "…": "as in attempts" },
  "attempts": [
    {
      "attempt": 1,
      "outcome": "failed",
      "started_at": "2026-12-22T22:53:26.002904Z",
      "finished_at": "2026-12-22T22:53:26.017319Z",
      "error": {
        "code": "invalid_input_type",
        "message": "The field 'total' isn't a number, so it can't be compared.",
        "reference": "9977f045-9636-44ee-b1be-d61d9e71a90a"
      },
      "reason": "permanent"
    }
  ],
  "inputs": [
    {
      "port": "main",
      "size_bytes": 34,
      "text": "{\"order\":\"A-1003\",\"total\":\"a lot\"}",
      "is_complete": true,
      "source": "amount",
      "source_port": "main"
    }
  ],
  "input_count": 1,
  "outputs": []
}
```

- `text` is JSON as text. It is **cut after 16,384 characters**, and `is_complete` is then false.
- The newest 20 attempts and the first 20 inputs are shown. `input_count` has the real number.
- **Everybody who is signed in can read this data**, with any [role](../architecture/security.md#roles).

### All attempts of a step

`GET /runs/{id}/steps/is_high/attempts` lists every attempt in pages, newest first. Each entry looks like those in `attempts` above. The list is empty until the step was started.

`GET /runs/{id}/events` lists what happened. Events contain no data:

```json
{
  "items": [
    { "sequence": 1, "type": "run_created", "node_id": null, "attempt": null, "occurred_at": "2026-12-22T22:53:25.544Z" },
    { "sequence": 2, "type": "run_started", "node_id": null, "attempt": null, "occurred_at": "2026-12-22T22:53:25.621Z" },
    { "sequence": 3, "type": "step_started", "node_id": "start", "attempt": 1, "occurred_at": "2026-12-22T22:53:25.955Z" }
  ],
  "next_cursor": null
}
```

[State machines](../architecture/state-machines.md) explains the states. The events of retries and deadlines are `step_retry_scheduled`, `step_retry_due` and
`run_expired`. The state `reused` belongs to [recovery runs](recovery.md#where-the-links-appear), and so do `recovers_run_id`, `recovered_by_run_id`, `origin_run_id` and `reused_from_run_id`.

## Cancel a run

```bash
curl -X POST http://localhost:8000/api/v1/runs/599bafdd-d833-487b-9719-7565231343e0/cancel
```

The answer is the run, now `cancelled`. It works for every run that hasn't ended, also without an engine and with node
types that this release doesn't know. Repeating it is harmless. A run that has succeeded or failed gives
`409 run_finished`. **Effects that steps already had outside FlowForge can't be undone**: see
[cancellation](../architecture/cancellation.md).

## Errors

In addition to the [general ones](workflows.md#errors-have-one-shape):

| Status | Code | Meaning |
| --- | --- | --- |
| 404 | `run_not_found`, `step_not_found`, `workflow_not_found`, `version_not_found` | |
| 409 | `workflow_not_published` | There is no version to run |
| 409 | `workflow_archived` | An archived workflow gets no new runs |
| 409 | `run_finished` | A run that has succeeded or failed can't be cancelled |
| 409 | `idempotency_key_reused` | The key belongs to a different run |
| 409 | `retries_not_enabled`, `workers_outdated` | The version is in format 2: see [workflows](workflows.md#errors-have-one-shape) |
| 409 | `version_not_runnable` | The version was valid once, but this release lacks one of its node types |
| 413 | `content_too_large` | More than 1 MiB, as sent or as stored. `1e15` is stored as `1000000000000000.0`. |
| 422 | `unprocessable_content` | The key is missing, or a field isn't valid |

## Timeline

`GET /runs/{id}/timeline` answers *Why is my run slow?*: see the [guide](../development/slow-runs.md).

```json
{
  "run_id": "599bafdd-d833-487b-9719-7565231343e0",
  "state": "succeeded",
  "as_of": "2026-12-28T13:00:09.100000Z",
  "created_at": "2026-12-28T13:00:00.000000Z",
  "started_at": "2026-12-28T13:00:00.120000Z",
  "finished_at": "2026-12-28T13:00:04.300000Z",
  "elapsed_ms": 4300,
  "phases": { "place": 120, "queue": 180, "executing": 4000, "lost": 0, "retry": 0, "other": 0 },
  "work": { "queue": 270, "executing": 7800, "lost": 0, "retry": 0 },
  "main_phase": "executing",
  "attempts": 6,
  "lost_attempts": 0,
  "retries": 0,
  "slowest": [{ "…": "up to 10 entries like in items, the longest executions first" }],
  "items": [
    {
      "node_id": "report",
      "name": "Write the report",
      "type": "core.pass_through",
      "attempt": 1,
      "phase": "finished",
      "outcome": "succeeded",
      "error_code": null,
      "trigger": "manual",
      "worker": "5b9f0a5e-6b4b-4d53-9d0f-5f0c7cf0d9b1",
      "ready_at": "2026-12-28T13:00:00.120000Z",
      "dispatched_at": "2026-12-28T13:00:00.130000Z",
      "started_at": "2026-12-28T13:00:00.150000Z",
      "finished_at": "2026-12-28T13:00:04.150000Z",
      "retry_at": null,
      "queue_ms": 30,
      "executing_ms": 4000,
      "retry_ms": null
    }
  ],
  "next_cursor": null
}
```

- **`phases` adds up to `elapsed_ms`**, except for rounding. Each moment of the run counts once, for the most advanced thing that happened at that time, in this order:

  | Phase | Meaning |
  | --- | --- |
  | `executing` | A worker executed a step. Includes loading its inputs, saving its result and waiting for the lock on the run. |
  | `lost` | Only attempts were open whose worker disappeared. The time until their leases ended. |
  | `queue` | Steps were ready, and no worker had taken one yet |
  | `retry` | Only waiting for the time of the next attempt |
  | `place` | Before the run was started: too many active runs, or no orchestrator |
  | `other` | The rest, such as the moments between two steps, and waits that nobody saved |

- **`work` adds up all steps**, so with parallel steps it is more than the elapsed time.
- `main_phase` is the largest of `phases`, or null if nothing has taken any time.
- **`null` means not known, and never zero.** When a step became ready is saved only for its latest attempt. For an earlier one it follows from the loss or the retry before it. For the first of several attempts nobody knows it.
- `dispatched_at` is when the step was **last** sent to the workers, only for the latest attempt. Null: not sent yet, or not known. It is saved just after sending, so it can be slightly later than `started_at`, and stays null if a worker was quicker. If it is null while the step waits, the queue is full, or the orchestrator or Redis is away.
- An entry whose `phase` isn't `finished` is still going on, and its last duration counts until `as_of`: `waiting_for_worker`, `executing` or `waiting_for_retry`.
- Steps that wait for others, were skipped or reused have no entry. `GET /runs/{id}/steps` has them.
- `items` comes in pages, in the order in which the attempts started. What hasn't started yet comes last. The sums are always about the whole run.
- No inputs, outputs or messages are shown.

## Remove the data of a run

`POST /runs/{id}/empty` erases the input and all outputs, for data that got there by mistake. **It can't be undone**, and includes all runs that [continue each other](recovery.md) with this one.
The answer is the run with an empty `input` and the time in `emptied_at`. Outputs are `null` from then on. States, times, events and reviews stay. Repeating it is harmless.
[What else may contain the data](../architecture/retention.md#removing-the-data-of-one-run).

| Status | Code | When |
| --- | --- | --- |
| 403 | `forbidden` | You aren't an administrator |
| 404 | `run_not_found` | There is no such run |
| 409 | `run_not_finished` | It, or a run that continues it, hasn't ended |
| 409 | `run_in_use` | Something else uses it at this moment. Try again. |
