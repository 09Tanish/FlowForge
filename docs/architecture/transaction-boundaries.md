# Transaction boundaries

What is saved together, which rows are locked, and what happens if something fails in between.

## Requests of the API

Each request has at most one transaction (`flowforge_api/database.py`). It is committed **before** the answer
is sent. Any error rolls everything back.

| Request | Locks | Written together |
| --- | --- | --- |
| Create workflow | – | The workflow |
| Update draft | Workflow, for change | Draft, revision and time |
| Publish | Workflow, for change | The version, the next draft, revision and time |
| Archive | Workflow, for change | Time of archiving and revision |
| Create run | Workflow, shared | The run, **all** of its steps, and the event `run_created` |
| Reading and validating | – | Nothing |

The shared lock lets many runs be created at once, but not while the workflow is being changed or archived.

If PostgreSQL doesn't answer within the limit, the client gets 503 `database_unavailable`. The commit may have
arrived even so, and the message says that. Repeating is safe for runs, which are found by their key, and
for changes, which are refused because of the revision. Creating a workflow again could create a second one.

## Creating a run

```mermaid
sequenceDiagram
  participant C as Client
  participant A as API
  participant K as Core
  participant P as PostgreSQL
  C->>A: POST /workflows/{id}/runs, Idempotency-Key "k"
  A->>P: Begin, shared lock on the workflow
  A->>P: Is there a run with key "k"?
  alt Yes, for the same version and input
    A-->>C: 200, the existing run
  else Yes, for something else
    A-->>C: 409 idempotency_key_reused
  else No
    A->>P: Load the published version
    A->>K: plan_execution, initial_execution
    K-->>A: Every step pending
    A->>P: Insert run, unless key "k" has been added meanwhile
    A->>P: Insert all steps, and the event run_created
    A->>P: Commit
    A-->>C: 201, state "pending"
  end
```

If two requests with the same key arrive together, the unique constraint makes the second wait for the first.
It then returns the same run.

## Events of a run

This is the contract for Phase 1C.2. `record_event` in `packages/shared/flowforge_shared/runs.py` implements
the saving, and tests use it. **Nothing calls it in the running system yet.**

```mermaid
sequenceDiagram
  participant E as Engine (1C.2)
  participant R as record_event
  participant K as Core
  participant P as PostgreSQL
  E->>P: Begin
  E->>R: StepSucceeded(node, attempt, ports) and the data
  R->>P: Lock the run
  R->>P: Load states, attempts and used ports
  R->>K: apply_event
  alt Late or repeated
    K-->>R: Ignored
    Note over R,P: Nothing is written
  else Impossible
    K-->>R: ExecutionError
    Note over E,P: Roll back
  else Accepted
    K-->>R: Transitions
    R->>P: Update only the steps that changed
    R->>P: Close the attempt, insert the outputs
    R->>P: Update the run if its state changed
    R->>P: Insert the event
    E->>P: Commit
  end
```

| Guarantee | How |
| --- | --- |
| State, output and event agree | They are in one transaction |
| Two events of one run are never decided from the same old state | The lock on the run |
| A late result can't replace the accepted one | The core ignores it by its attempt number. The primary key of the outputs would refuse it as well. |
| There is one state machine | `record_event` contains no rule about states. It saves what the core decided. |
| A step is executed only after its start was saved | The engine has to commit `StepStarted` **before** it executes anything |

The caller owns the transaction, so the engine can add its own changes, such as a lease, to the same one.

## When several transactions lock

A transaction locks one workflow or one run, never two of the same kind. Creating a run locks the workflow
first, and events lock only the run. No two of them can wait for each other.
