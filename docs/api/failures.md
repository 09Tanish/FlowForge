# Failures API

Every failed run, why it failed, and what people did about it. General rules, such as pages and errors, are in
[workflows](workflows.md#rules-for-every-request), and the reasons for this design in [failed runs, reviews and
recovery](../architecture/dead-letter-management.md).

| Request | Purpose | Success |
| --- | --- | --- |
| `GET /failures` | List failed runs, the latest first | 200 |
| `GET /failures/{run_id}` | Read one of them | 200 |
| `PUT /failures/{run_id}/review` | Save what people found out | 200 |
| `GET /runs/{id}/steps/{node_id}/attempts` | List all attempts of a step, newest first: see [runs](runs.md#all-attempts-of-a-step) | 200 |

Continuing a failed run is the [recovery API](recovery.md). It is switched off.

## List failures

```bash
curl 'http://localhost:8000/api/v1/failures?review=open&reason=permanent&limit=1'
```

```json
{
  "items": [
    {
      "run_id": "b70ea969-3ab6-47ae-bd89-da0cd99b1940",
      "workflow_id": "8bca72a7-180f-485f-9725-e766958bf251",
      "workflow_version": 1,
      "workflow_name": "Review large orders",
      "failed_at": "2026-12-25T19:43:34.327019Z",
      "error_code": null,
      "failed_step_count": 1,
      "failed_steps": [
        {
          "node_id": "is_high",
          "name": "Above 1000?",
          "type": "core.condition",
          "attempts": 1,
          "retries": 0,
          "lost_attempts": 0,
          "reason": "permanent",
          "error": {
            "code": "invalid_input_type",
            "message": "The field 'total' isn't a number, so it can't be compared.",
            "reference": "ff17b1a3-2e7e-4e3e-8e00-a2a778048ad7"
          }
        }
      ],
      "review": {
        "status": "open",
        "note": "",
        "updated_at": null
      },
      "recovers_run_id": null,
      "recovered_by_run_id": null
    }
  ],
  "next_cursor": null
}
```

| Field | Meaning |
| --- | --- |
| `error_code` | Why the **run** failed: `deadline_exceeded`, or null if a step was the reason |
| `failed_steps` | At most 20, those that failed first at the top. The first one is usually the cause. Empty if only the deadline passed. |
| `failed_step_count` | The real number of failed steps |
| `attempts` | How often the step was tried: `retries` + `lost_attempts` + 1 |
| `retries` | Attempts that failed and were followed by a retry |
| `lost_attempts` | Attempts before the last one whose worker disappeared |
| `reason` | Why there was no other attempt: see [the reasons](../architecture/retry-policy.md#the-decision-step-by-step). **Null for runs that failed before migration `0005`**, because nobody knows it. |
| `error` | As for every [attempt](runs.md#look-at-a-run). It never contains data of the workflow. |
| `review` | [What people did about it](#reviews) |
| `recovers_run_id`, `recovered_by_run_id` | The run that this one [continues](recovery.md), and the one that continues it |

Only failed runs are here. Cancelled runs aren't, because somebody ended them on purpose. A run in which a step has failed, but others are still in progress, appears when it has
ended.

### Filters

| Parameter | Values |
| --- | --- |
| `workflow_id` | One workflow |
| `reason` | `permanent`, `not_in_policy`, `outcome_unknown`, `retries_exhausted`, `time_exhausted`, `losses_exhausted`, `run_already_failed` or `deadline_exceeded` |
| `code` | One [code](../architecture/error-handling.md#codes) of a step, such as `service_failed` |
| `review` | `open`, `investigating`, `resolved` or `ignored` |
| `recovered` | `true`: another run continues it. `false`: none does. |
| `limit`, `cursor` | As in every list |

A run is found if **one** of its failed steps fits, whichever of them that is. With a reason and a code, the same step has to have both. `deadline_exceeded` is the exception: it belongs to the run, so
the code may belong to any of its steps.

## Read a failure

`GET /failures/{run_id}` has the same fields for one run, and `recovery` with [what continuing it would do](recovery.md#look-first): `possible`, `obstacle`, `reused_step_count`,
`skipped_step_count`, `repeated_step_count` and `needs_confirmation`. A run that doesn't exist, or that hasn't failed, gives `404 failure_not_found`.

Data of the workflow isn't here: read [the run and its steps](runs.md#look-at-a-run) for that.

## Reviews

```bash
curl -X PUT http://localhost:8000/api/v1/failures/c46e4ce5-d24c-4d2d-9f33-026930172c2f/review \
  -H 'Content-Type: application/json' -d '{"status": "investigating", "note": "The shop has a new limit. Asked them to raise it."}'
```

```json
{
  "status": "investigating",
  "note": "The shop has a new limit. Asked them to raise it.",
  "updated_at": "2026-12-25T19:43:41.002240Z"
}
```

| Status | Meaning |
| --- | --- |
| `open` | Nobody has looked at it. The default, for which nothing is saved. Choosing it again removes the review with its note. |
| `investigating` | Someone is looking at it |
| `resolved` | Done |
| `ignored` | Nothing will be done |

- **A review never changes a run**, and nothing changes a review automatically. It is for people only.
- The request replaces the whole review. A missing `note` means an empty one.
- The note has at most 2,000 characters. **It is stored as readable text, and everybody who reaches the API can read it.** Don't put passwords in it.
- An `open` failure can't have a note. A request with both is refused, so that no text gets lost unnoticed.
- The last change wins, and `updated_at` shows when it was. Who made it can't be saved, because there is no sign-in yet.
- Repeating a request is harmless. Only `updated_at` changes.

## Errors

In addition to the [general ones](workflows.md#errors-have-one-shape):

| Status | Code | Meaning |
| --- | --- | --- |
| 404 | `failure_not_found` | There is no failed run with this ID |
| 413 | `content_too_large` | The review has more than 32 KiB |
| 422 | `note_not_allowed` | `open` together with a note |
| 422 | `unprocessable_content` | A filter or field isn't valid |
