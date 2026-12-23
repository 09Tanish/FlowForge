# Execution engine

One process, `services/engine`, executes runs. It is separate from the API, as
[decision 0005](../decisions/0005-one-engine-process-in-phase-1.md) says. The API only saves work and shows results.

```mermaid
flowchart LR
  client["Client"] -->|"create, cancel, read"| api["API"]
  api --> pg[("PostgreSQL")]
  subgraph engine["Engine: one process"]
    orchestrator["Orchestrator loop"]
    worker["Worker loop"]
    renewal["Lease renewal"]
    threads["One thread for each handler"]
    worker --> threads
  end
  orchestrator -->|"start runs, end lost attempts"| pg
  worker -->|"claim, load, save"| pg
  renewal -->|"extend leases"| pg
  core["packages/core<br/>decides"] -.- orchestrator
  core -.- worker
```

| Part | Job | File |
| --- | --- | --- |
| Orchestrator | After a start, checks unfinished runs once. Starts pending runs. Ends attempts whose lease is over. | `orchestrator.py` |
| Worker | [Claims](task-claiming.md) ready steps, [executes](node-execution.md) them, saves the result | `worker.py` |
| Renewal | Extends the [leases](execution-leases.md) of the steps in progress | `worker.py` |
| Storage | Transactions, the cache, runs that are set aside, and the loop | `storage.py` |

The orchestrator and the worker never call each other. Both see only what is in PostgreSQL, so Phase 2 can
make two processes of them. Neither contains a rule about states: `packages/core` decides, and
`packages/shared/flowforge_shared/runs.py` saves the decision. Redis isn't used.

## One run

```mermaid
sequenceDiagram
  participant A as API
  participant P as PostgreSQL
  participant O as Orchestrator
  participant W as Worker
  participant H as Handler
  A->>P: Save run, steps, run_created
  O->>P: Transaction: StartRun, first steps ready
  loop Until no step is ready
    W->>P: Transaction 1: claim, StepStarted, attempt with lease
    W->>P: Transaction 2: read the inputs
    Note over W,H: No transaction is open
    W->>H: Execute in a thread
    H-->>W: Outputs or an error
    W->>W: Check outputs
    W->>P: Transaction 3: outputs, end of the attempt, next steps, event
  end
  Note over W,P: The last result also ends the run
```

[Transaction boundaries](transaction-boundaries.md) lists what each transaction writes.

## States by example

`start → check → high` or `normal`, where the condition chooses `normal`:

| After | start | check | high | normal | Run |
| --- | --- | --- | --- | --- | --- |
| The API saved it | pending | pending | pending | pending | pending |
| `StartRun` | ready | pending | pending | pending | running |
| `StepStarted(start, 1)` | running | pending | pending | pending | running |
| `StepSucceeded(start, 1)` | succeeded | ready | pending | pending | running |
| `StepStarted(check, 1)` | succeeded | running | pending | pending | running |
| `StepSucceeded(check, 1, {false})` | succeeded | succeeded | skipped | ready | running |
| `StepStarted(normal, 1)`, then `StepSucceeded` | succeeded | succeeded | skipped | succeeded | succeeded |

All rules are in [state machines](state-machines.md) and [branches, joins and failures](failure-semantics.md).

## Loops

A loop repeats its work at once while there is some, and otherwise waits `ENGINE_POLL_SECONDS` (0.5). The end of a
step wakes the worker early. After an error the pause doubles, up to 5 seconds. An idle engine therefore asks
PostgreSQL a few times each second, whatever is stored there.

## The cache

The core decides from the state of the whole run. Loading it for every event took 7.5 ms with 1,000 steps, so the
engine remembers the state after each commit. Every change of a run adds an event with the next number.
**After locking the run, the engine compares the number of the last event**, and loads the state again if it
differs, for example because the API cancelled the run. The copy is never trusted without this check. Plans of
published versions are kept as well, because versions never change. Both caches hold up to 50,000 steps.

## A run that can't continue

If one run can't be read, for example because this release lacks its node type, the engine logs its ID and leaves
it alone for 60 seconds, so the others continue. The run **keeps its state** until the reason is gone. It isn't
failed automatically, because an update may repair it. [Cancelling](cancellation.md) it is always possible, and is the
way to end it for good. Any number of such runs doesn't delay the others.

## Start and stop

- Compose starts the engine after the migrations. It doesn't wait for Redis or the API.
- `SIGTERM` stops claiming. Steps in progress get `ENGINE_SHUTDOWN_SECONDS` (10) to finish. What is still running
  then is left to its lease, as after a crash.
- If hanging handlers hold every place, the engine ends with exit code 1, and Compose starts it again: see
  [what can be interrupted](node-execution.md#what-can-be-interrupted).
- The container is healthy if both loops completed a round in the last 30 seconds.

## Settings

| Variable | Default | Meaning |
| --- | --- | --- |
| `ENGINE_CONCURRENCY` | 4 | Steps at the same time |
| `ENGINE_LEASE_SECONDS` | 30 | How long a step waits after a crash |
| `ENGINE_POLL_SECONDS` | 0.5 | Pause when there is nothing to do, up to 10 |
| `ENGINE_MAX_ATTEMPTS` | 3 | Starts of a step before the engine gives up, if attempts keep getting lost |
| `ENGINE_STEP_TIMEOUT_SECONDS` | 30 | Limit for one execution |
| `ENGINE_MAX_DATA_BYTES` | 1048576 | Largest output of a port, and largest total input of a step |
| `ENGINE_SHUTDOWN_SECONDS` | 10 | Time for steps in progress when stopping |

Compose passes on the first two.

## Troubleshooting

| What you see | Likely reason | What to do |
| --- | --- | --- |
| Runs stay pending | The engine isn't running | `docker compose ps engine`, then `docker compose logs engine` |
| A step stays running after a crash | Its lease isn't over yet | Wait up to `ENGINE_LEASE_SECONDS` |
| `This run can't be continued` in the log | Unknown node type or damaged rows | Update FlowForge, or cancel the run |
| `StuckError`, then a restart | Handlers that never return | Look for steps that failed with `timeout` |
| `PostgreSQL did not answer` | It is down or overloaded | The engine continues by itself, and logs `Working again` |
| A step failed with a reference | | Look for the reference in the log of the engine |
| `recovery_limit_exceeded` | The engine died three times during this step | Look for restarts, for example because of memory |
| `Result ignored` | The run was cancelled, or a newer attempt took over | Nothing. This is the protection at work. |

## Limits

- One engine process is supported. Tests run several at once to prove that claims are exclusive, but operating them
  is Phase 2.
- About 25 to 30 ms per step in one run, almost all of it for PostgreSQL. See the
  [benchmark](../benchmarks/phase-1c-engine.md).
- A failed step isn't retried. Only lost attempts are repeated. Retries are Phase 2.
