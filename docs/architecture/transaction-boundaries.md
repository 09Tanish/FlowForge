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
| [Continue a run](linked-recovery.md#how-a-run-is-created) | Workflow, shared. Not the run, because it has ended. | The new run with both links, **all** of its steps, and the event `run_created` |
| Cancel run | Run | Its state, all unfinished steps, open attempts, the event |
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

`save_event` in `packages/shared/flowforge_shared/runs.py` saves everything that happens to a run in the engine. The API
uses `cancel_run` in the same file, which does the same for `CancelRun` without the definition of the workflow. Three more functions there belong to [retries
and deadlines](retry-scheduling.md): `save_failure` lets the core decide what follows a failure and then calls `save_event`. `wake_runs` and `expire_run` need no
definition.

```mermaid
sequenceDiagram
  participant E as Worker or orchestrator
  participant R as save_event
  participant K as Core
  participant P as PostgreSQL
  E->>P: Begin, lock the run
  E->>P: Events since the remembered one
  opt Others have changed the run
    E->>K: Apply their events to the remembered state
  end
  opt That isn't possible
    E->>P: Load states, attempts and used ports
  end
  E->>R: StepSucceeded(node, attempt, ports) and the data
  R->>K: apply_event
  alt Late or repeated
    K-->>R: Ignored
    Note over R,P: Nothing is written
  else Impossible
    K-->>R: ExecutionError
    Note over E,P: Roll back
  else Accepted
    K-->>R: Transitions
    R->>P: One statement: the steps that changed, the attempt, the outputs, the run if its state changed, and the event
    E->>P: Commit
  end
```

| Transaction of the engine | Locks | Written together |
| --- | --- | --- |
| Start a run | Run | Its state, the first ready steps, the event |
| Find what has to be [sent](dispatch-reconciliation.md) | – | Nothing |
| **Send to Redis** | **No transaction is open** | |
| Save the time of sending | Those steps, without waiting: `SKIP LOCKED` | `dispatched_at`, if the attempt is still the same |
| Forget the times after Redis lost everything | All ready steps, without waiting | `dispatched_at` is emptied |
| [Claim](task-claiming.md), also [several steps](task-claiming.md#several-steps-of-one-run) of one run | Run | `claimed_at`, the steps as running, for each its attempt with its lease and its event |
| Load inputs | – | Nothing |
| **Execute the node** | **No transaction is open** | |
| Save a result, also [several](#several-results-in-one-transaction) of one run | Run | Outputs, end of the attempt, all steps it decides, the end of the run if it was the last, the event |
| Save a failure | Run | End of the attempt with its code. Either the step as waiting, with its time and its count, or as failed with the final reason and everything that follows. `parked`, the event |
| [Wake](retry-scheduling.md#making-steps-ready) due steps | Up to 100 runs, without waiting: `SKIP LOCKED` | Steps as ready, `parked` off, one event for each step |
| [Delete or empty](retention.md) old runs | All runs that continue each other, without waiting: `SKIP LOCKED` | Nothing, unless all of them were locked and have ended. Then all or none. |
| End a run at its [deadline](retry-scheduling.md#deadlines) | Run | The run as failed with its code, all unfinished steps and open attempts as cancelled, the event |
| Wake or end a run that others always use | That run, [with a limit](#when-a-run-is-always-in-use) for the wait | The same |
| Renew a lease | The attempt | The end of the lease |
| Give up the lost attempts of one run | Run, [with a limit](#when-a-run-is-always-in-use) for the wait, then these attempts | For each: its end with the reason, the step as ready or failed, the event |
| Check after becoming active | Run | Nothing, or what `recover` completed, and `run_recovered`. For runs with a wrong flag: `parked` |
| [Report](worker-registry.md) of a worker | Its own row in `workers` | That row |
| Mark silent workers and forget old ones | Those rows | Their state |

| Guarantee | How |
| --- | --- |
| State, output and event agree | They are in one transaction |
| Two events of one run are never decided from the same old state | The lock on the run |
| A late result can't replace the accepted one | The core ignores it by its attempt number. The primary key of the outputs would refuse it as well. |
| There is one state machine | None of these functions contains a rule about states. They save what the core decided. |
| A step is executed only after its start was saved | The engine commits `StepStarted` **before** it executes anything |

## When a transaction doesn't end

A process gives up every transaction after `DATABASE_TIMEOUT_SECONDS` (10) and rolls it back. If it dies, its connection closes and PostgreSQL does the
same at once. But a process that is **frozen, or whose network is gone**, can't give up anything, and its locks would stop everybody else who needs
the same run. So each connection has the same limit in PostgreSQL, `idle_in_transaction_session_timeout`: PostgreSQL ends the transaction, and the others
continue. When the process comes back, it gets a new connection, and its old attempt is checked like any other late one.

## When several transactions lock

A transaction locks one workflow or one run, never two of the same kind, with one exception: waking due steps locks up to 100 runs. It takes only those that
are free and never waits for one, so nobody can wait for it in a circle. Creating a run locks the workflow
first, and events lock only the run, before its steps and attempts. Renewing a lease locks one attempt and nothing
else. The dispatcher locks steps without their run, but never waits for a lock. Nothing that locks a run or a step also locks a row in `workers`. No two of
them can wait for each other.

### Several results in one transaction

While a result waits for the lock on its run, other results of the same run and worker join it (`Worker.record`). When the lock is there, the
group is closed and saved, one event after another in the order in which they came. Nobody waits for others: a group only forms while the lock is taken anyway.

| What goes wrong | What happens |
| --- | --- |
| One result can't be saved | The transaction ends without effect. Then each is saved alone, and only the bad one fails. |
| One result is out of date | The core ignores it, and the others count |
| PostgreSQL is away | Each tries again by itself, as long as its lease lasts |
| The step of one result is cancelled | The others are saved |
| The worker dies before the commit | All of the group are lost and come again. Those are at most the 4 steps that the worker had anyway. |

## When a run is always in use

Whoever needs a busy run has to **queue** for it. `SKIP LOCKED` never joins the queue, so in a busy run it may find nothing for as long as the run is
busy. That was [F-24](../reviews/f24-lock-starvation.md). These rules follow from it, also for due retries and deadlines:

| Rule | Reason |
| --- | --- |
| `SKIP LOCKED` only for work that anybody may do later, never as the only way to something that is due | Otherwise nobody ever does it in a busy run |
| Search without locks, then lock **one** run | Who waits holds nothing that others need, so nothing can deadlock and no other run is affected |
| Every wait has a limit, `lock_timeout` for this transaction | A run that stays locked must not keep the others waiting |
| After the wait, look again | What was found before is only a hint |
| A wait that was too long is no fault of the run | It isn't [set aside](execution-engine.md#a-run-that-cant-continue), and has another turn |
| The next turn comes after those who were waiting, not after everybody who comes later | Otherwise new work could postpone it forever |

The [leadership](dispatcher-ownership.md) is a lock of another kind. It belongs to a connection and not to a transaction, and nobody waits for it: who
doesn't get it asks again later.
