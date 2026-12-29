# Failed runs, reviews and recovery

| Part of this page | State |
| --- | --- |
| Why there was no further attempt | Built in 2C.2 |
| The list of failures, all attempts of a step, reviews, the page **Failures** | Built in 2C.3: [API](../api/failures.md) |
| [Recovery runs](#recovery-runs) | Built in 2C.4 and **switched off**: [how](linked-recovery.md), [lineage](recovery-lineage.md), [safety](recovery-safety.md), [API](../api/recovery.md) |

With the closed [switch](phase-2c-readiness.md#the-switch), a failed run can be found and reviewed, and people see what continuing it would do. The reasons and alternatives are in [decision
0011](../decisions/0011-retries-and-terminal-failures.md), R-9 and R-10.

A **dead letter** is work that nobody will try again automatically, so a person has to look at it. In FlowForge that is a **failed run**.

## Where everything is

There is no second place for failures (P2-4). The list is worked out from the runs and their attempts each time.

| Needed | Where | Since |
| --- | --- | --- |
| Failed step | `step_attempts`: run ID and node ID, outcome `failed` | Phase 1 |
| Run and version of the workflow | `runs`: `id`, `workflow_id`, `workflow_version` | Phase 1 |
| What went wrong | `step_attempts.error_code`: [all codes](retry-policy.md#which-failure-means-what) | Phase 1, four codes 2C.2 |
| **Why there was no further attempt** | `step_attempts.final_reason`: [all reasons](retry-policy.md#the-decision-step-by-step) | 2C.2 |
| Every attempt before | `step_attempts`: one row for each, never changed or deleted | Phase 1 |
| Details that are safe to show | A message without data, and a reference for the log. No input, output, exception text or stack trace. | Phase 1 |
| Whether it can be continued | Not saved. Worked out from the states when someone asks. | 2C.4 |
| **What a person did about it** | `run_reviews` | 2C.3 |
| What continues it | `runs.recovers_run_id` of the new run | 2C.4 |

**The list has one entry for each failed run**, not for each step. A run can have several failed steps, and one that missed its deadline has none.
Cancelled runs aren't in the list, because a person ended them on purpose. They can be continued as well.

## API

Under `/api/v1`, with the [rules for every request](../api/workflows.md#rules-for-every-request). The exact descriptions are the [failures API](../api/failures.md) and the [recovery API](../api/recovery.md).
This section explains the design.

| Request | Purpose | Success | State |
| --- | --- | --- | --- |
| `GET /failures` | List failed runs, the latest first | 200 | Built |
| `GET /failures/{run_id}` | One of them, and what a recovery would do | 200 | Built |
| `GET /runs/{id}/recovery` | The same with the steps | 200 | Built. An addition to the design, for the web interface. |
| `PUT /failures/{run_id}/review` | Save what people found out | 200 | Built |
| `GET /runs/{id}/steps/{node_id}/attempts` | All attempts of a step, the newest first | 200 | Built |
| `POST /runs/{id}/recovery` | Continue a failed or cancelled run with a new one | 201, or 200 if it exists already | Built, behind the switch |

### List failures

| Parameter | Values |
| --- | --- |
| `workflow_id` | One workflow |
| `reason` | The category: `permanent`, `not_in_policy`, `outcome_unknown`, `retries_exhausted`, `time_exhausted`, `losses_exhausted`, `run_already_failed` or `deadline_exceeded` |
| `code` | One code, such as `service_failed` |
| `review` | `open`, `investigating`, `resolved` or `ignored` |
| `recovered` | `true` or `false`: whether another run continues it |
| `limit`, `cursor` | As in every list |

A run is found if **one** of its failed steps fits. With a reason and a code, the same step must have both. What is still to do is
`GET /failures?recovered=false&review=open`.

```json
{
  "items": [
    {
      "run_id": "3f7f0c52-8a51-4bd0-9f0c-0d6a4c1b7e11",
      "workflow_id": "b8a4a6de-4a5e-4c0e-8f1c-6f2f6a1f9c55",
      "workflow_version": 3,
      "workflow_name": "Send customers to the CRM",
      "failed_at": "2027-02-01T09:14:07.512034Z",
      "error_code": null,
      "failed_step_count": 1,
      "failed_steps": [
        {
          "node_id": "send",
          "name": "Update the contact",
          "type": "crm.update_contact",
          "attempts": 6,
          "retries": 5,
          "lost_attempts": 0,
          "reason": "retries_exhausted",
          "error": {
            "code": "dependency_unavailable",
            "message": "The service could not be reached.",
            "reference": "5b0c6a5e-7f0c-4a44-9a3b-1c1f2a9b7d20"
          }
        }
      ],
      "review": { "status": "open", "note": "", "updated_at": null },
      "recovers_run_id": null,
      "recovered_by_run_id": null
    }
  ],
  "next_cursor": null
}
```

- `error_code` belongs to the run, and is `deadline_exceeded` or null.
- `failed_steps` has the first 20. `failed_step_count` is the real number.
- **`reason` is null for runs that failed before 2C.2.** It wasn't saved then, and isn't guessed now.

### Look at one

`GET /failures/{run_id}` has the same fields, and what a recovery would do, without creating it:

```json
{
  "recovery": {
    "possible": true,
    "obstacle": null,
    "reused_step_count": 1,
    "skipped_step_count": 0,
    "repeated_step_count": 1,
    "needs_confirmation": []
  }
}
```

`obstacle` is the code that `POST` would answer with, such as `workflow_archived`. `needs_confirmation` lists the steps whose [outcome is
unknown](#steps-that-need-a-confirmation). A run that didn't fail gives `404 failure_not_found`.

### Attempts

`GET /runs/{id}/steps/{node_id}` keeps showing the newest 20, and another request has all of them in pages. An attempt that was followed by a retry
looks like this:

```json
{
  "attempt": 2,
  "outcome": "retry_scheduled",
  "started_at": "2027-02-01T09:03:44.120482Z",
  "finished_at": "2027-02-01T09:03:46.731905Z",
  "reason": null,
  "error": {
    "code": "dependency_unavailable",
    "message": "The service could not be reached.",
    "reference": "0f6cf0f7-12a5-4a52-8a5c-2c7f6f3f1a77"
  }
}
```

Existing answers get new fields, and none of the old ones changes:

| Answer | New |
| --- | --- |
| Run | `deadline_at`, `error_code`, `recovers_run_id`, `recovered_by_run_id`, `origin_run_id` |
| Step | `retries`, `retry_at` and the state `waiting`, `reused_from_run_id` and the state `reused` |
| Attempt | `reason`, and the outcome `retry_scheduled` |
| Operations | `steps.waiting_for_retry` and `runs.parked`. The existing `steps.waiting` keeps its meaning: ready, but not claimed. |

### Reviews

```bash
curl -X PUT http://localhost:8000/api/v1/failures/3f7f0c52-8a51-4bd0-9f0c-0d6a4c1b7e11/review \
  -H 'Content-Type: application/json' -d '{"status": "investigating", "note": "Asked the provider."}'
```

| Status | Meaning |
| --- | --- |
| `open` | Nobody has looked at it. The default, for which nothing is saved. Setting it again removes the note. |
| `investigating` | Someone is looking at it |
| `resolved` | Done, with or without a recovery run |
| `ignored` | Nothing will be done |

- **A review never changes a run**, and nothing changes a review automatically. It is for people only.
- The note has at most 2,000 characters. It is stored as readable text, so it must not contain passwords.
- The last change wins, and `updated_at` shows when it was. **Who made it can't be saved** before FlowForge has a sign-in.
- **An open failure has no note.** A request with both is refused, because the note would be lost without a word. That is more exact than the design.
- The run isn't locked for a review, because a failed run never changes. Two people at the same time wait for each other only at the row of the review.

## Recovery runs

**Built in 2C.4, behind the closed switch.** This is the design that was accepted. [Linked recovery](linked-recovery.md) describes what was built.

A run that has ended is never opened again. A recovery is a **new run** with a link to the old one. It takes over what succeeded, and executes
everything else.

```mermaid
flowchart TB
  subgraph old["Run A failed and stays as it is"]
    direction LR
    a1["load<br/>succeeded"] --> a2["pay<br/>succeeded"] --> a3["send<br/><b>failed</b>"] --> a4["report<br/>cancelled"]
  end
  subgraph new["Run B continues A"]
    direction LR
    b1["load<br/>reused"] --> b2["pay<br/>reused"] --> b3["send<br/>pending"] --> b4["report<br/>pending"]
  end
  old -.->|"results of load and pay"| new
```

```bash
curl -i -X POST http://localhost:8000/api/v1/runs/3f7f0c52-8a51-4bd0-9f0c-0d6a4c1b7e11/recovery \
  -H 'Content-Type: application/json' -d '{"confirm": []}'
```

`201` with the new run:

```json
{
  "id": "c2a0b1de-93f4-4f0b-8a63-5b1f0e2d7a90",
  "workflow_id": "b8a4a6de-4a5e-4c0e-8f1c-6f2f6a1f9c55",
  "workflow_version": 3,
  "workflow_name": "Send customers to the CRM",
  "state": "pending",
  "created_at": "2027-02-01T10:02:51.004117Z",
  "started_at": null,
  "finished_at": null,
  "deadline_at": null,
  "error_code": null,
  "recovers_run_id": "3f7f0c52-8a51-4bd0-9f0c-0d6a4c1b7e11",
  "recovered_by_run_id": null,
  "origin_run_id": "3f7f0c52-8a51-4bd0-9f0c-0d6a4c1b7e11",
  "step_counts": { "reused": 1, "pending": 1 },
  "input": { "customer": "C-1003" }
}
```

| Step in the old run | In the new run |
| --- | --- |
| Succeeded, or itself reused | `reused`. It isn't executed. Its result is read from the run that has it. |
| Skipped | `skipped`, because the condition before it is reused as well |
| Failed, cancelled | `pending`. It starts again with attempt 1 and all retries. |

| Rule | Why |
| --- | --- |
| Same version, same input | Otherwise nobody could tell whether the old results still fit |
| **Once for each run** | Two at the same time could repeat the same effect. Asking again gives the existing run, so no `Idempotency-Key` is needed. |
| If the new run fails, *that one* can be continued | So the runs form a chain, not a tree |
| Its deadline starts anew | It is a new run |
| Everything outside keeps [the identity of the operation](retry-policy.md#four-identities) | A service that recognises repetitions still does so |
| Also for runs of format 1 | Nothing in the format is needed for it |

The core has these rules in `continue_run`. It refuses results of another workflow or version, and a saved state that contradicts the workflow. "Once
for each run" is ensured by a [unique index](recovery-lineage.md#why-it-is-a-chain).

**Skipped steps are taken over before the new run starts.** Otherwise a run that is cancelled at once would have a `reused` step behind a `cancelled`
one, which no rule allows.

### When may a result be reused?

Only if all of this is true:

1. The step **succeeded** and its result was accepted. Late results that were ignored were never saved.
2. **Everything before it is taken over, too.** So it would get exactly the same inputs again.
3. Version of the workflow, settings and input of the run are the same. The API ensures that.
4. The type of node has the same version. Its meaning never changes: see [node contracts](node-contracts.md).
5. The result still exists. [Old runs](retention.md) are deleted as a whole chain, and one whose data was removed can't be continued.

**A reused result is as old as the first run.** A price, a token or a list that was loaded then isn't loaded again. Whoever needs fresh data starts a
normal run.

### Steps that need a confirmation

The recovery would execute a step again that may already have had its effect. That needs a decision by a person, so the request must name the step. It
concerns steps

- that failed with the reason `outcome_unknown`, or
- that have effects and were in progress when the run was cancelled or its deadline passed.

Without the name, the answer is `409` and nothing is created:

```json
{
  "error": {
    "code": "confirmation_required",
    "message": "Nobody knows whether these steps had their effect. Name them in \"confirm\" to execute them again.",
    "request_id": "4416afdc-33ba-437e-9be4-2cfccf6d74a1",
    "nodes": ["pay"]
  }
}
```

`nodes` is a new optional field in the [shape of errors](../api/workflows.md#errors-have-one-shape). Only this code uses it.

If the effect *did* happen, the run can't be continued in 2C: the steps after it need a result that FlowForge doesn't have. Entering one by hand comes
with the connectors.

### Refused

| Status | Code | When |
| --- | --- | --- |
| 404 | `run_not_found` | |
| 409 | `run_not_recoverable` | It succeeded, hasn't ended, or its saved data is damaged |
| 409 | `confirmation_required` | See above |
| 409 | `workflow_archived` | An archived workflow gets no new runs |
| 409 | `version_not_runnable` | This release lacks one of its types of nodes |
| 409 | `retries_not_enabled`, `workers_outdated` | The [switch](phase-2c-readiness.md#the-switch) is off, or an old worker is still there |
| 422 | `unprocessable_content` | `confirm` names a step that needs no confirmation, or doesn't exist |

## What a person does

The column "Then" needs the open switch wherever it says recovery run. Until then only a new run is possible, which repeats everything.

| Reason | First question | Then |
| --- | --- | --- |
| `retries_exhausted`, `time_exhausted`, `not_in_policy` | Is the service back? | Recovery run. If it happens often: a longer policy in the next version. |
| `permanent`, because of the data | What is wrong with the input? | A new run with the right input |
| `permanent`, because of the workflow | What is wrong with the workflow? | A new version, and a **new run that repeats everything**, also what had effects |
| `permanent`, with `authentication_failed` | Who can correct the credential? | Recovery run afterwards |
| **`outcome_unknown`** | **Did it happen? Look at the service, not at FlowForge.** | It didn't: recovery run with a confirmation. It did: finish the rest by hand, and set the review to `resolved`. |
| `losses_exhausted` | Why do the workers end? | Recovery run, when that is clear |
| `deadline_exceeded` | Is the result still useful? | Recovery run, or `ignored` |
| `run_already_failed` | What about the other failed step? | Decide about that one |

## Cost

**The list as it was built** answers its first page through the API in 10 ms, beside 100,000 failed runs: see the [benchmark](../benchmarks/phase-2c3.md). Two things differ from the
prototype below:

- **A code together with a reason** needs statistics in PostgreSQL, `st_step_attempts_failure`. Without them it expects few failures with both, and collects all of them instead of stopping after the
  first page: 230 ms instead of 14.
- The names of the steps are read from the workflow. That is slow only for a page with [many very large ones](../benchmarks/phase-2c3.md#names-of-steps).

Before anything was built, it was measured with the [prototype](phase-2c-readiness.md#evidence): 201,000 runs, of which 106,000 have failed.

| Question | Time |
| --- | --- |
| First page | 0.4 ms |
| A page far behind | 0.4 ms |
| Still to do: not recovered, not reviewed | 0.4 ms |
| Frequent code, rare code | 0.5 ms, 0.8 ms |
| Workflow with many failures | 0.6 ms |
| Workflow with 20 failures among 106,000 | 12 ms. Another index of 6 MB would make it 0.4 ms. It isn't worth it yet. |
| 13 attempts of a step | 0.1 ms |

What was built is [measured](../benchmarks/phase-2c4.md). The prototype:

| Recovery run | Time |
| --- | --- |
| Referring to the results | Not measurable: one ID in each reused step |
| Copying 10,000 small results | 257 to 299 ms |
| Copying 100 results of 1 MiB | 2.1 to 2.6 s, and 100 MB more to store |

## Web interface

The page **Failures** has the list with its filters. The page of one failure shows its failed steps, all attempts, and a form for the review. If somebody else changed the
review while the form was open, it says so instead of replacing it silently. A waiting step shows when it will be tried again.

The pages of a failure and of a cancelled run show what would be reused, skipped and executed. The button **Continue in a new run** opens a dialog that asks about each step in doubt, and every run of a chain
links to the others. With the closed switch the page says why the button doesn't work. The rules of [CLAUDE.md](../../CLAUDE.md)
apply: nothing by colour alone, everything by keyboard and at 360 px.
