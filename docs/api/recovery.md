# Recovery API

Continue a run that has failed or was cancelled. What succeeded isn't executed again. General rules, such as errors, are in [workflows](workflows.md#rules-for-every-request).
How it works is in [linked recovery](../architecture/linked-recovery.md), and what it can't promise in [recovery safety](../architecture/recovery-safety.md).

| Request | Purpose | Success |
| --- | --- | --- |
| `GET /runs/{run_id}/recovery` | Show what continuing it would do. Nothing is created. | 200 |
| `POST /runs/{run_id}/recovery` | Continue it in a new run | 201, or 200 if that was done already |

**Switched off.** As long as `API_RETRIES_ENABLED` is `false`, which is the default, `POST` answers `409 retries_not_enabled` and creates nothing. That holds for every workflow, also
for format 1. `GET` works, and names that obstacle.

A run whose data [was removed](runs.md#remove-the-data-of-a-run) can't be continued: `409 run_emptied`.

## Look first

```bash
curl http://localhost:8000/api/v1/runs/e93ce08e-81e9-4ff5-ae1c-066bf2ff2fb2/recovery
```

| Field | Meaning |
| --- | --- |
| `run_id`, `state`, `started_at`, `finished_at` | The run that would be continued |
| `possible` | Whether a request would create a run, once it confirms what has to be confirmed |
| `obstacle` | The [code](#errors) that a request would get, or null |
| `recovered_by_run_id` | The run that continues this one already. Then `possible` is false and `obstacle` is null, because nothing is wrong. |
| `reused_step_count`, `skipped_step_count`, `repeated_step_count` | Steps that would be taken over, stay skipped, or be executed. Null if that can't be worked out. |
| `needs_confirmation` | The steps that have to be named in `confirm` |
| `doubtful_steps` | The same steps with name, type and `cause`: `failed` without saying whether it had its effect, or `interrupted` when the run was cancelled or its deadline passed |
| `reused_steps`, `skipped_steps`, `repeated_steps` | At most 50 of each. The numbers above are complete. |

The answer is only true at this moment. `POST` decides everything again.

## Continue a run

```bash
curl -i -X POST http://localhost:8000/api/v1/runs/e93ce08e-81e9-4ff5-ae1c-066bf2ff2fb2/recovery \
  -H 'Content-Type: application/json' -d '{"confirm": []}'
```

`201`, with the address of the new run in `Location`:

```json
{
  "id": "231999d1-a012-4646-b6e3-5791050c165c",
  "workflow_id": "a0281e2b-a7cd-48a5-a689-2b452daa009a",
  "workflow_version": 1,
  "workflow_name": "Deliver an order",
  "state": "pending",
  "created_at": "2026-12-25T21:21:09.421950Z",
  "started_at": null,
  "finished_at": null,
  "deadline_at": null,
  "error_code": null,
  "trigger": "recovery",
  "recovers_run_id": "e93ce08e-81e9-4ff5-ae1c-066bf2ff2fb2",
  "recovered_by_run_id": null,
  "origin_run_id": "e93ce08e-81e9-4ff5-ae1c-066bf2ff2fb2",
  "step_counts": { "pending": 2, "reused": 4 },
  "input": { "order": "A-2001" }
}
```

- **Each run is continued once.** Another request gets the same run with `200`, however much later it comes and whatever it confirms. So no `Idempotency-Key` is needed. If the
  answer got lost, send the request again.
- That also works after the switch was closed or the workflow was archived, because nothing new is created.
- The new run has the same version and the same input. Its deadline begins when it starts.
- If the new run fails, continue *that one*.

### Confirm what is in doubt

If a step may already have had an effect outside, the answer is `409`, and nothing was created or called:

```json
{
  "error": {
    "code": "confirmation_required",
    "message": "Nobody knows whether these steps had their effect. Name them in \"confirm\" to execute them again.",
    "request_id": "4416afdc-33ba-437e-9be4-2cfccf6d74a1",
    "nodes": ["charge"]
  }
}
```

**Look at the other service first.** Naming the step, `{"confirm": ["charge"]}`, means "execute it again, even if that makes it happen twice". It doesn't prove that it didn't happen. If it did
happen, don't continue the run: see [what to do then](../architecture/recovery-safety.md#if-it-did-happen).

All steps in doubt have to be named, and no others.

## Errors

| Status | Code | When |
| --- | --- | --- |
| 404 | `run_not_found` | |
| 409 | `run_not_recoverable` | It succeeded, hasn't ended, or what is saved of it is incomplete or contradicts its workflow |
| 409 | `workflow_archived` | An archived workflow gets no new runs |
| 409 | `retries_not_enabled` | The switch is closed |
| 409 | `workers_outdated` | A worker that isn't offline can't execute recovery runs |
| 409 | `version_not_runnable` | This release lacks one of its types of nodes |
| 409 | `confirmation_required` | See above. `nodes` names the steps. No other code has that field. |
| 422 | `unprocessable_content` | `confirm` names a step that doesn't exist or needs no confirmation, or the body is something else |

They are checked in this order, after the question whether the run is being continued already.

## Where the links appear

| Answer | Fields |
| --- | --- |
| Runs, in lists and alone | `recovers_run_id`: the run before. `recovered_by_run_id`: the run after. `origin_run_id`: the first one of the chain, null for the first one itself. |
| Steps | The state `reused`, and `reused_from_run_id`: the run in which the step really succeeded. Its outputs are shown as if they were here. It has no attempts here. |
| Failures | `recovers_run_id`, `recovered_by_run_id`. A single failure also has `recovery`, the short form of the preview. |

| List | Filter |
| --- | --- |
| `GET /runs?chain_of={run_id}` | All runs of its chain, the latest first, whichever of them is named. An unknown run gives an empty list. |
| `GET /failures?recovered=false` | Failures that nobody has continued. `true`: those that were. |

What is still to do is `GET /failures?recovered=false&review=open`.
