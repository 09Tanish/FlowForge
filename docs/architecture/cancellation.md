# Cancellation

`POST /api/v1/runs/{id}/cancel` ends a run that is pending or running. The API does this itself, in one transaction
with the lock on the run. It doesn't need the engine, so a run can also be cancelled while no orchestrator and no worker is there.

**Nor does it need the definition of the workflow.** Every valid run can be cancelled, also if this release no longer
knows one of its node types or versions. The core decides this in `cancel`, from the state of the steps alone, because
the connections between them don't matter. `apply_event` uses the same function for `CancelRun`, so there is one rule.

```mermaid
sequenceDiagram
  participant C as Client
  participant A as API
  participant P as PostgreSQL
  participant W as Worker
  W->>P: Commit: step running
  C->>A: POST /runs/{id}/cancel
  A->>P: Lock run, CancelRun, commit
  A-->>C: 200, state "cancelled"
  Note over W: Still executing
  W->>P: StepSucceeded
  P-->>W: The core ignores it. Nothing is written.
```

| Steps | Afterwards |
| --- | --- |
| Succeeded, failed or skipped | Unchanged. Their outputs stay visible. |
| Pending or ready | Cancelled, never started |
| Running | Cancelled at once. Their attempt ends as `cancelled`. |

- **Repeating the request** gives 200 and the same run.
- **A run that has succeeded or failed** gives 409 `run_finished` and doesn't change.
- **If the last result and the cancellation arrive together**, the lock decides which comes first. The run ends in one
  of the two ways, never in a mixture.
- **After a deployment** the run stays cancelled, whichever node types come or go.
- Each worker that executes one of its steps learns about it with the next renewal of the lease or when it saves the result. It then drops the work.

**What a step has already done elsewhere can't be undone.** A sent message stays sent. The execution of a running
node isn't interrupted either, only its result is thrown away. The built-in nodes have no outside effects.

The tests are in `tests/integration/test_engine_cancellation.py`, with the real API and PostgreSQL.
