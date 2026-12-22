# Runs API

General rules, such as pages and errors, are in [workflows](workflows.md#rules-for-every-request).

> **Nothing executes runs yet.** A new run and all of its steps stay `pending`. The engine is Phase 1C.2.

| Request | Purpose | Success |
| --- | --- | --- |
| `POST /workflows/{id}/runs` | Create a run of a published version | 201, or 200 if it exists already |
| `GET /runs` | List runs, newest first. Filters: `workflow_id`, `state`. | 200 |
| `GET /runs/{id}` | Read a run with its input | 200 |
| `GET /runs/{id}/steps` | List the state of each step, by node ID | 200 |
| `GET /runs/{id}/events` | List what happened, oldest first | 200 |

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
  "state": "pending",
  "created_at": "2026-12-22T22:03:31.103404Z",
  "started_at": null,
  "finished_at": null,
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

`GET /runs/599bafdd-d833-487b-9719-7565231343e0/steps`:

```json
{
  "items": [
    { "node_id": "greeting", "state": "pending", "attempt": 0 },
    { "node_id": "start", "state": "pending", "attempt": 0 }
  ],
  "next_cursor": null
}
```

`GET /runs/599bafdd-d833-487b-9719-7565231343e0/events`:

```json
{
  "items": [
    { "sequence": 1, "type": "run_created", "node_id": null, "attempt": null, "occurred_at": "2026-12-22T22:03:31.124234Z" }
  ],
  "next_cursor": null
}
```

[State machines](../architecture/state-machines.md) explains the states. The outputs of steps have no endpoint
yet, because nothing produces any.

## Errors

In addition to the [general ones](workflows.md#errors-have-one-shape):

| Status | Code | Meaning |
| --- | --- | --- |
| 404 | `run_not_found`, `workflow_not_found`, `version_not_found` | |
| 409 | `workflow_not_published` | There is no version to run |
| 409 | `workflow_archived` | An archived workflow gets no new runs |
| 409 | `idempotency_key_reused` | The key belongs to a different run |
| 409 | `version_not_runnable` | The version was valid once, but this release lacks one of its node types |
| 413 | `content_too_large` | More than 1 MiB |
| 422 | `unprocessable_content` | The key is missing, or a field isn't valid |
