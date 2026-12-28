# Schedules API

A schedule runs a published version by itself. The API only saves it. The [scheduler](../architecture/scheduling.md)
creates the runs, and has to be started: `docker compose --profile scheduling up`. General rules, such as pages and
errors, are in [workflows](workflows.md#rules-for-every-request).

| Request | Purpose | Success |
| --- | --- | --- |
| `POST /workflows/{id}/schedules` | Create one | 201 |
| `GET /schedules` | List them, newest first. Filters: `workflow_id`, `enabled` | 200 |
| `GET /schedules/{id}` | Read one, with its next five occurrences | 200 |
| `PATCH /schedules/{id}` | Change the given fields. Needs `If-Match` | 200 |
| `POST /schedules/{id}/pause` | Stop creating runs | 200 |
| `POST /schedules/{id}/resume` | Go on from now | 200 |
| `DELETE /schedules/{id}` | Delete it | 204 |
| `GET /schedules/{id}/occurrences` | What happened, newest first | 200 |
| `POST /schedules/preview` | The next five occurrences of a cadence, without saving | 200 |

## Create

```bash
curl -X POST http://localhost:8000/api/v1/workflows/$WORKFLOW/schedules \
  -H 'Content-Type: application/json' \
  -d '{"cron": "30 2 * * mon-fri", "time_zone": "Europe/Berlin", "input": {"n": 1}}'
```

| Field | Meaning | Default |
| --- | --- | --- |
| `cron` | [Five fields](../architecture/scheduling.md#cron-expressions). Give this or `interval_seconds` | |
| `interval_seconds` | Every so many seconds, at least 60, counted from now | |
| `time_zone` | IANA name, for `cron` | `UTC` |
| `version` | The published version that runs. It stays, also when a newer one is published | The latest |
| `input` | The input of every run, with the same limit as for a run. Don't put passwords in it | `{}` |
| `missed` | `skip` or `latest`: [missed times](../architecture/scheduling.md#missed-times) | `skip` |
| `overlap` | `allow`, or `skip` while a run of this schedule hasn't ended | `allow` |

The answer has an `ETag` and these fields besides the ones above:

| Field | Meaning |
| --- | --- |
| `latest_version` | If it is higher than `workflow_version`, a newer version exists |
| `enabled`, `paused_reason` | `by_person`, `workflow_archived` or `invalid_version` while it is paused |
| `next_at`, `next_occurrences` | In UTC. Null and empty while it is paused |
| `overdue` | It was due more than 60 seconds ago: **no scheduler seems to work** |
| `revision` | Changes with every change by a person and with a pause, not when an occurrence is handled |

## Change, pause, delete

`PATCH` takes the same fields, with the `ETag` in `If-Match`: without it the answer is 428, with an old one 412. A
new `cron` replaces the interval and the other way round. A new cadence or time zone counts from now.
`{"version": null}` moves the schedule to the latest version.

Resuming never makes up for what would have happened during the pause. Deleting hides the schedule. Its history
and its runs stay in the database, but the API doesn't show the history any more.

## Occurrences

```json
{
  "items": [
    {
      "due_at": "2027-03-29T00:30:00Z",
      "outcome": "run_created",
      "run_id": "b70ea969-3ab6-47ae-bd89-da0cd99b1940",
      "reason": null,
      "missed": 0,
      "missed_at_least": false,
      "created_at": "2027-03-29T00:30:00.412Z"
    }
  ],
  "next_cursor": null
}
```

| `outcome` | Meaning |
| --- | --- |
| `run_created` | `run_id` is its run |
| `skipped_missed` | It was too late, and the schedule skips what was missed |
| `skipped_overlap` | A run of the schedule hadn't ended |
| `refused` | No run may be created, `reason` says why: `retries_not_enabled`, `workers_outdated`, `version_not_runnable` or `key_taken` |
| `workflow_archived` | The workflow is archived, so the schedule was paused |

`missed` counts the occurrences that never ran, and `missed_at_least` says that there were more than were counted.

## Errors

| Status | Code | When |
| --- | --- | --- |
| 404 | `schedule_not_found`, `workflow_not_found`, `version_not_found` | It doesn't exist, or was deleted |
| 409 | `workflow_archived`, `workflow_not_published`, `version_not_runnable` | |
| 409 | `retries_not_enabled`, `workers_outdated` | A version in format 2, as when [starting a run](runs.md) |
| 412, 428 | `revision_outdated`, `revision_required` | `PATCH` without the current `ETag` |
| 413 | `content_too_large` | The input |
| 422 | `unprocessable_content` | `fields` names what is wrong, such as `body.cron`. Values are never repeated |
