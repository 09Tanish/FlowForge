# Execution engine

`services/engine` executes runs. It is one program with two roles, which are separate processes: **one active orchestrator** and **any number of
workers**. Both are separate from the API, which only saves work and shows results. How they work together is in
[distributed workers](distributed-workers.md). This page is about what is inside.

```mermaid
flowchart LR
  client["Client"] -->|"create, cancel, read"| api["API"]
  api --> pg[("PostgreSQL")]
  subgraph one["Role orchestrator: one active process"]
    leadership["Leadership"]
    orchestrator["Orchestrator loop"]
    recovery["Recovery loop"]
    dispatcher["Dispatcher loop"]
    listener["Listener"]
  end
  subgraph many["Role worker: 1 to N processes"]
    worker["Worker loop"]
    renewal["Lease renewal"]
    reports["Reports"]
    threads["One thread for each handler"]
    worker --> threads
  end
  leadership ---|"advisory lock"| pg
  orchestrator -->|"start runs, wake retries, end at deadlines"| pg
  recovery -->|"end lost attempts"| pg
  dispatcher -->|"find ready steps"| pg
  dispatcher -->|"send"| redis[("Redis")]
  redis -->|"deliver"| worker
  worker -.->|"signal"| redis
  redis -.-> listener
  worker -->|"claim, load, save"| pg
  renewal -->|"extend leases"| pg
  reports -->|"heartbeats"| pg
  core["packages/core<br/>decides"] -.- orchestrator
  core -.- recovery
  core -.- worker
```

| Part | Role | Job | File |
| --- | --- | --- | --- |
| Leadership | Orchestrator | Makes sure that [one is active](dispatcher-ownership.md) | `leadership.py` |
| Orchestrator | Orchestrator | Checks unfinished runs once after it became active. Starts pending runs. Makes steps ready whose [retry is due](retry-scheduling.md#making-steps-ready), and ends runs at their deadline. | `orchestrator.py` |
| Recovery | Orchestrator | Ends attempts whose lease is over, also in [runs that are always in use](crash-recovery.md#when-a-lost-attempt-is-noticed). Does the same for due retries and deadlines of such runs. It may have to wait for a run, so it is a loop of its own. | `orchestrator.py` |
| Dispatcher, listener | Orchestrator | [Sends](dispatch-reconciliation.md) ready steps to Redis, and again if nobody claims them. Listens for signals of workers. | `dispatcher.py` |
| Worker | Worker | Receives messages, [claims](task-claiming.md) the steps, [executes](node-execution.md) them, saves the result | `worker.py` |
| Renewal | Worker | Extends the [leases](execution-leases.md) of the steps in progress | `worker.py` |
| Reports | Worker | Tells the [registry](worker-registry.md) how it is doing | `registry.py` |
| Stream | Both | [Commands](consumer-groups.md) to Redis, and the [messages](message-contracts.md) | `stream.py`, `messages.py` |
| Storage | Both | Transactions, the cache, runs that are set aside, and the loop | `storage.py` |
| Monitoring | Both | [Log entries and counters](redis-delivery.md#what-can-be-seen) | `monitoring.py` |
| Start and stop | Both | `ENGINE_ROLE` decides what a process does. `all` is one of each, for development. | `main.py` |

The parts never call each other. They see only what is in PostgreSQL and Redis, so it makes no difference whether they share a process. A wake-up
saves time, and nothing depends on it. None of them contains a rule about states: `packages/core` decides, and
`packages/shared/flowforge_shared/runs.py` saves the decision. Redis only [delivers](redis-delivery.md).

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
    Note over P,W: The dispatcher sends a message through Redis
    W->>P: Transaction 1: claim, StepStarted, attempt with lease
    W->>P: Transaction 2: read the inputs
    Note over W,H: No transaction is open
    W->>H: Execute in a thread
    H-->>W: Outputs or an error
    W->>W: Check outputs
    W->>P: Transaction 3: outputs, end of the attempt, next steps, event
    W-->>O: Signal through Redis, if steps became ready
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

A loop repeats its work at once while there is some, and otherwise waits `ENGINE_POLL_SECONDS` (0.5). A ready step wakes the dispatcher, with a
[signal](distributed-workers.md#the-way-of-one-step) if it is in another process. The worker's pause is the waiting for messages, and the end of a step
wakes it early. After an error the pause doubles, up to 5 seconds. So idle processes ask PostgreSQL and Redis a few times each second, whatever is
stored there.

All loops of a process share one thread, so whatever stops it stops all of them, in the middle of a transaction too. Python's search for unused objects did that for
about 0.1 s each time. `gc.freeze()` at the start excludes everything that was loaded by then, and 0.01 s are left: see the
[measurement](../benchmarks/phase-2c2.md#ten-thousand-retries-at-the-same-moment).

## The cache

The core decides from the state of the whole run. Loading it for every event took 7.5 ms with 1,000 steps, so each process remembers the state at
the moment of each commit. Every change of a run adds an event with the next number. **After locking the run, a process reads the events since the
one it remembers:**

| What it finds | What it does |
| --- | --- |
| Only the event that it remembers | The state is still right |
| Up to 100 more events, for example because other workers saved results | The core applies them to the remembered state, in the same order. The result is the saved state. |
| Not the event that it remembers, a gap, a type of event that this release doesn't know, `run_recovered`, or more than 100 | It loads the whole state |

The copy is never trusted without this question, which is asked under the lock. So it is a shortcut and not a second truth. Before milestone 2B every
change by another process led to loading everything, and that was why several engines were slow on one run: see the
[benchmark](../benchmarks/phase-2b.md#why-it-was-slow). Tests compare the state that was caught up with the one that is loaded, for random runs.

Plans of published versions are kept as well, because versions never change. Both caches hold up to 50,000 steps.

## A run that can't continue

If one run can't be read, for example because this release lacks its node type, the engine logs its ID and leaves
it alone for 60 seconds, so the others continue. The run **keeps its state** until the reason is gone. It isn't
failed automatically, because an update may repair it. [Cancelling](cancellation.md) it is always possible, and is the
way to end it for good. Any number of such runs doesn't delay the others.

## Start and stop

- Compose starts both roles after the migrations and Redis. They don't wait for the API or for each other.
- `SIGTERM` lets a worker finish its steps within `ENGINE_SHUTDOWN_SECONDS` (10), and leaves the others to their leases: see
  [graceful shutdown](graceful-shutdown.md).
- If hanging handlers hold every place, the worker ends with exit code 1, and Compose starts it again: see
  [what can be interrupted](node-execution.md#what-can-be-interrupted).
- A container is healthy if each of its loops completed a round in the last 30 seconds, and a waiting orchestrator if it was able to ask for the leadership.
  So without Redis or PostgreSQL it becomes unhealthy, which is a signal for people. Nothing restarts it, and it continues by itself.

## Settings

| Variable | Default | Meaning |
| --- | --- | --- |
| `ENGINE_ROLE` | `all` | `orchestrator`, `worker`, or `all` for one of each |
| `ENGINE_WORKER_NAME` | The host name | What the [registry](worker-registry.md) calls a worker |
| `ENGINE_CONCURRENCY` | 4 | Steps at the same time, for each worker |
| `DATABASE_POOL_SIZE` | 7 | Connections of a worker to PostgreSQL. Compose takes it from `ENGINE_DATABASE_POOL_SIZE`. |
| `ENGINE_MAX_ACTIVE_RUNS` | 1000 | Runs in progress. New ones and due retries of [parked](retry-scheduling.md#places) ones wait until one has ended, and get every other place. |
| `ENGINE_LEASE_SECONDS` | 30 | How long a step waits after a crash |
| `ENGINE_LEADER_SECONDS` | 10 | How long an orchestrator that can't be reached stays the active one |
| `ENGINE_HEARTBEAT_SECONDS` | 5 | How often a worker reports. After three times this long it counts as offline. |
| `ENGINE_SHUTDOWN_SECONDS` | 10 | Time for steps in progress when stopping. [Compose has to wait longer.](graceful-shutdown.md#how-long-it-takes-at-most) |
| `ENGINE_POLL_SECONDS` | 0.5 | Pause when there is nothing to do, up to 10 |
| `ENGINE_MAX_ATTEMPTS` | 3 | Starts of a step before the engine gives up, if attempts keep getting lost |
| `ENGINE_STEP_TIMEOUT_SECONDS` | 30 | Limit for one execution |
| `ENGINE_MAX_DATA_BYTES` | 1048576 | Largest output of a port, and largest total input of a step |

Compose passes on those that are in `.env.example`, and those of the [delivery](redis-delivery.md#settings). All processes of an installation should
have the same values, except for the role, the name and the number of places.

## Troubleshooting

`GET /api/v1/operations` is the first place to look: see the [operations API](../api/operations.md).

| What you see | Likely reason | What to do |
| --- | --- | --- |
| Runs stay pending | No orchestrator is active, or too many runs are in progress | `docker compose ps orchestrator`, then its log |
| Runs are running, but their steps stay ready | Redis is away, or there is no worker with a free place | `docker compose ps redis worker` |
| Workers stay `starting` | They can't read the queue, because Redis or the orchestrator is missing | The same |
| A worker is `offline` and `silent` | It was killed, or can't reach PostgreSQL | Its log. Its steps are repeated when their leases end. |
| A step stays running after a crash | Its lease isn't over yet | Wait up to `ENGINE_LEASE_SECONDS` |
| `This run can't be continued` in the log | Unknown node type or damaged rows | Update FlowForge, or cancel the run |
| `Claim declined` again and again | Only some workers know the type of node | [Update the other workers](distributed-claiming.md#workers-that-differ) |
| `StuckError`, then a restart | Handlers that never return | Look for steps that failed with `timeout` |
| `PostgreSQL did not answer`, `Redis did not answer` | It is down or overloaded | The engine continues by itself, and logs `Working again` |
| `TooManyConnectionsError` | More workers than PostgreSQL accepts | [Limits of the connections](distributed-workers.md#limits-of-everything) |
| Many `Claim refused` with `duplicate` | Steps wait in Redis for longer than `ENGINE_RECONCILE_SECONDS` | Harmless. Choose a [longer interval](backpressure.md#choosing-the-interval). |
| `Message refused` | Something else writes to the stream, or the versions differ | See [message contracts](message-contracts.md) |
| `Stream created` more than once | Redis has lost its data | Nothing. Everything was sent again. |
| A step failed with a reference | | Look for the reference in the logs of the workers |
| `recovery_limit_exceeded` | Workers died three times during this step | Look for restarts, for example because of memory |
| `Result ignored` | The run was cancelled, or a newer attempt took over | Nothing. This is the protection at work. |

## Limits

- Without Redis no new step starts: see [0009](../decisions/0009-redis-delivery.md).
- One run executes at most about 120 steps per second on the [measured](../benchmarks/phase-2b.md) machine, however many workers there are, because each step changes the run twice under its lock. Several runs
  are faster together: see the [benchmark](../benchmarks/phase-2b.md).
- A failed step is only retried if its node has a [retry policy](retry-policy.md). That needs format 2, which is still [switched
  off](phase-2c-readiness.md#the-switch). Lost attempts are always repeated, if that can't do harm.
