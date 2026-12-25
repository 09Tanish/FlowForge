# Redis delivery

How a ready step gets from PostgreSQL to a worker. **PostgreSQL holds the truth. A message in Redis is only a hint**, and
nothing is executed before PostgreSQL has confirmed it. The decision is [0009](../decisions/0009-redis-delivery.md).

```mermaid
flowchart LR
  api["API"] -->|"create, cancel"| pg[("PostgreSQL<br/>the truth")]
  subgraph one["Orchestrator, one active process"]
    orchestrator["Orchestrator and recovery loops"]
    dispatcher["Dispatcher loop"]
    orchestrator -.->|"wake up"| dispatcher
  end
  worker["Workers, 1 to N"]
  orchestrator -->|"start runs, end lost attempts"| pg
  dispatcher -->|"1. find ready steps<br/>3. save the time of sending"| pg
  dispatcher -->|"2. XADD"| redis[("Redis Stream<br/>hints")]
  redis -->|"4. XREADGROUP"| worker
  worker -->|"5. claim, commit<br/>7. save the result"| pg
  worker -->|"6. XACKDEL"| redis
  worker -.->|"8. signal: more steps are ready"| redis
  redis -.->|"wake up"| dispatcher
```

| Page | Contents |
| --- | --- |
| [Message contracts](message-contracts.md) | Fields, versions, what happens to invalid messages |
| [Dispatch and reconciliation](dispatch-reconciliation.md) | Which steps are sent, when, and in which order |
| [Consumer groups](consumer-groups.md) | Reading, acknowledging, taking over, creating the group again |
| [Backpressure](backpressure.md) | How much waits where, and fairness |
| [Failure matrix](delivery-failure-matrix.md) | Every failure with its answer and its test |
| [Task claiming](task-claiming.md) | The transaction that decides |

## One step

```mermaid
sequenceDiagram
  participant D as Dispatcher
  participant P as PostgreSQL
  participant R as Redis
  participant W as Worker
  Note over P: A result was committed. The next step is ready.
  D->>P: Transaction 1: ready steps that weren't sent, or too long ago
  P-->>D: run, node, attempts so far
  Note over D,R: No transaction is open
  D->>R: XADD NOMKSTREAM: v, run_id, node_id, attempt
  R-->>D: ID
  D->>P: Transaction 2: dispatched_at, if it is still the same attempt
  R->>W: XREADGROUP, at most as many as there are free places
  W->>P: Transaction 3: lock the run, compare, StepStarted, attempt with lease
  alt Committed
    W->>W: Begin to execute
    W->>R: XACKDEL
  else Refused: duplicate, outdated, cancelled, ...
    W->>R: XACKDEL
  else PostgreSQL doesn't answer
    Note over W: Neither executed nor acknowledged. Ask again.
  end
```

## Guarantees

| Promise | How |
| --- | --- |
| **No accepted result is lost** | Results are only in PostgreSQL. Redis never holds one. |
| **No ready step is forgotten** | The reconciliation finds it in PostgreSQL, whatever Redis knows |
| **No handler begins before its claim is committed** | The task is created after the transaction has ended. If the answer is lost, it isn't created at all. |
| **A step has at most one open attempt** | The lock on the run, the core, and the index `uq_step_attempts_open`. With [several workers](distributed-claiming.md) as with one. |
| **An old message changes nothing** | It names an attempt number that isn't the next one |
| **A cancelled or finished run stays as it is** | The claim needs a run that is `running`, checked under its lock |

**What isn't promised: that a step is delivered or executed exactly once.** Delivery is at least once. If a worker dies during a
step, its node may be executed again, unless its type isn't `repeatable`. [Crash recovery](crash-recovery.md) explains it.

## Transaction boundaries

| Between | If the process or connection ends here |
| --- | --- |
| Step became ready – sending | The step has no `dispatched_at`, and is sent in the next pass |
| Sending – saving `dispatched_at` | It is sent again. The copy is refused. |
| Delivery – commit of the claim | The message stays unacknowledged. Someone takes it over after `ENGINE_REDELIVERY_SECONDS`. |
| Commit of the claim – acknowledgement | The message comes again and is refused. The lease decides about the attempt. |
| Acknowledgement – execution | Nothing in Redis any more. The lease is enough. |

**No transaction is ever open while Redis is asked.** A frozen Redis can't hold a lock or a connection of PostgreSQL.

## The connection

`packages/shared/flowforge_shared/redis.py` has the only client, for the API and the engine.

| | Ordinary commands | Reading from the stream |
| --- | --- | --- |
| Limit for one command, everything included | `DEPENDENCY_TIMEOUT_SECONDS` (2) | The same, plus the 2 seconds that it waits for messages |
| Connections | At most 10. Others wait, within the same limit. | 1 of its own |
| Repeated by the client | **Never** | **Never** |

"Everything included" means: waiting for a free connection, connecting, signing in, sending and reading. Before, ten hidden retries
could make 26 seconds out of 2 (finding F-17), and could have added a message several times. Now the dispatcher and the
worker decide themselves what to do after an error, because only they know whether repeating is safe. A cancelled or
interrupted command closes its connection, so that no late answer reaches the next command, and gives its place back.

After an error the loop waits 1, 2, 4 and then 5 seconds. One entry in the log says that Redis is away, one that it is back.

## Configuration of Redis

| | |
| --- | --- |
| Version | 8.8 or newer, for `XNACK`. `XACKDEL` needs 8.2 and `XREADGROUP … CLAIM` 8.4. Compose uses 8.12.2, the client is redis-py 8.2.1. Every command was tried with exactly these. |
| Persistence | Compose turns on the append-only file. It only saves the reconciliation some work. **Nothing relies on it**: the tests use a Redis that keeps nothing. |
| `maxmemory-policy` | `noeviction`, which is the default. If Redis removed the stream because of memory, that would be a loss like any other. |
| Memory | A few hundred bytes for each waiting message, and [few are waiting](backpressure.md) |
| Separation | One stream name for each installation: `ENGINE_STREAM`. The [signals](distributed-workers.md#the-way-of-one-step) of the workers are in a second stream, with `:signal` at the end of its name. It never has more than one entry. |

## Settings

| Variable | Default | Meaning |
| --- | --- | --- |
| `ENGINE_STREAM` | `flowforge:steps` | Name of the stream |
| `ENGINE_DISPATCH_BATCH` | 20 | Most messages sent at once |
| `ENGINE_DISPATCH_BACKLOG` | 20 | Most steps that wait in Redis |
| `ENGINE_RECONCILE_SECONDS` | 30 | After this time a step that nobody claimed is sent again |
| `ENGINE_REDELIVERY_SECONDS` | 10 | After this time a message that a worker neither claimed nor refused goes to another |

## What can be seen

Important events are entries in the log with `event`, `reason` and the IDs, never with contents of a message or a step. Each process
counts them, and logs the numbers when it stops (`Engine stopped`, `counts`). Workers also report them to the [registry](worker-registry.md), and the
[operations API](../api/operations.md) adds them up. `monitoring.py` gives them the shape of Prometheus counters, so that milestone 2D only has to
publish them.

| `event` | `reason` | Level |
| --- | --- | --- |
| `message_sent` | `first`, or `again` by the reconciliation | DEBUG |
| `sending_failed` | Type of the error, or `not_added` | WARNING |
| `message_refused` | `malformed`, `unsupported_version` | WARNING |
| `messages_expired` | | INFO |
| `claim_accepted` | | DEBUG |
| `claim_refused` | `duplicate`, `outdated`, `run_not_running`, `step_not_ready`, `unknown_step`, `unknown_attempt` | INFO |
| `acknowledgement_failed` | Type of the error | WARNING |
| `claim_declined` | `unsupported_node`: [another worker](distributed-claiming.md#workers-that-differ) can execute it | INFO |
| `attempt_lost` | `repeated`, or the code of the failure if it isn't repeated | WARNING |
| `recovery_postponed` | | WARNING. The run was [in use for too long](transaction-boundaries.md#when-a-run-is-always-in-use). |
| `retry_scheduled` | Code of the failure | INFO, with the delay |
| `retry_due` | | DEBUG |
| `run_expired` | | WARNING. The [deadline](retry-scheduling.md#deadlines) came. |
| `due_postponed` | | WARNING. The same as `recovery_postponed`, for a retry or a deadline. |
| `worker_silent` | | WARNING |
| `signal_failed` | Type of the error | DEBUG |
| `stream_created` | `stream_missing`, `group_missing` | WARNING |
| `redis_recovered` | | INFO |

## Limits

- **Without Redis nothing new is executed.** Work continues by itself when it is back.
- **If only messages disappear and the stream stays**, which needs someone to remove entries by hand, the wait is up to
  `ENGINE_RECONCILE_SECONDS`.
- If a signal gets lost, the dispatcher notices a new ready step in its next pass, after at most `ENGINE_POLL_SECONDS`.
- The stream is one line for all types of nodes. See [workers that differ](distributed-claiming.md#workers-that-differ).
