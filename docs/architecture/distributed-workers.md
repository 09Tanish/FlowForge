# Distributed workers

FlowForge executes runs with one active orchestrator and any number of workers, each a process of its own. **They never talk to
each other.** They share PostgreSQL, which decides, and Redis, which only carries hints. The decision is
[0010](../decisions/0010-distributed-workers.md).

```mermaid
flowchart LR
  client["Client"] --> api["API"]
  api -->|"runs, cancellations"| pg[("PostgreSQL<br/>the truth")]
  subgraph active["Orchestrator, active"]
    orchestrator["Orchestrator and recovery loops"]
    dispatcher["Dispatcher loop"]
    listener["Listener"]
    listener -.->|"wake up"| dispatcher
    orchestrator -.->|"wake up"| dispatcher
  end
  standby["Orchestrator, standby<br/>optional"]
  subgraph workers["1 to N workers"]
    w1["Worker"]
    w2["Worker"]
    w3["Worker"]
  end
  orchestrator -->|"start, recover"| pg
  dispatcher -->|"find ready steps"| pg
  active ---|"advisory lock"| pg
  standby -.-|"asks for the lock"| pg
  dispatcher -->|"messages"| redis[("Redis<br/>hints")]
  redis --> workers
  workers -.->|"signal"| redis
  redis -.-> listener
  workers -->|"claims, leases, results, heartbeats"| pg
```

| Page | Contents |
| --- | --- |
| [Dispatcher ownership](dispatcher-ownership.md) | Why only one orchestrator is active, and how another one takes over |
| [Distributed claiming](distributed-claiming.md) | Why several workers never execute one attempt twice |
| [Worker registry](worker-registry.md) | Which workers there are |
| [Heartbeats](worker-heartbeats.md) | What they mean, and what they never decide |
| [Graceful shutdown](graceful-shutdown.md) | What happens on `SIGTERM`, and how long it takes at most |
| [Distributed recovery](distributed-recovery.md) | Every way a process can disappear |

## Who does what

| Role | Does | Doesn't |
| --- | --- | --- |
| **Orchestrator** | Starts pending runs, checks unfinished runs once after it became active, ends attempts whose lease is over, marks silent workers | Execute steps |
| **Dispatcher**, a part of the orchestrator's process | Finds ready steps in PostgreSQL, sends messages, sends them again if nobody claims them, limits the backlog, shares it fairly between runs | Decide which steps are ready |
| **Worker** | Receives messages, claims in PostgreSQL, executes, renews its leases, checks and saves results, gives its places back | Start runs, send messages, decide what follows |

`packages/core` is still the only place with rules about runs. The orchestrator and the workers ask it, and save what it decided.

**Orchestrator and dispatcher share a process** because both have to be active exactly once, and both are small: in the
[measurements](../benchmarks/phase-2b.md#where-the-processor-time-goes) they never needed more than 0.4 of a core together, with up to about 230 steps per second. Separating them
would add a second leadership without any use.

## The way of one step

```mermaid
sequenceDiagram
  participant A as Worker A
  participant P as PostgreSQL
  participant R as Redis
  participant D as Dispatcher
  participant B as Worker B
  A->>P: Save a result. The next steps are ready.
  A->>R: Signal
  R->>D: Wake up
  D->>P: Which ready steps weren't sent?
  D->>R: Messages
  R->>B: Deliver
  B->>P: Claim: lock the run, compare, StepStarted, lease, commit
  B->>R: Acknowledge
  B->>B: Execute
  B->>P: Save the result
```

**The signal** is an entry in a second small stream, `ENGINE_STREAM` with `:signal` at its end, which keeps only the last one. It says "look
now" and nothing else. If it gets lost, the dispatcher looks after `ENGINE_POLL_SECONDS` anyway. A worker sends it after a result that
made steps ready, and when half of the backlog was claimed.

`NOTIFY` of PostgreSQL would do the same without Redis. But transactions with a `NOTIFY` commit one after another, whatever they are
about. In a test with 16 connections, PostgreSQL then committed half as many of them: see
[0010](../decisions/0010-distributed-workers.md#alternatives).

## Starting them

```bash
docker compose up --build --scale worker=4
```

| | |
| --- | --- |
| Name of a worker | Its host name, which Docker makes unique for each container. `ENGINE_WORKER_NAME` changes it. |
| Identity of a worker | A random ID for each start. Leases and messages carry it, so two workers with the same name can't be mixed up. |
| Published ports | None. Neither the orchestrator nor the workers listen on anything. |
| Order | PostgreSQL and Redis healthy, migrations done, then both roles in any order. A worker that comes first waits until the queue exists. |
| Second orchestrator | `--scale orchestrator=2` adds a standby. It isn't needed: Compose restarts one that ended. |
| Without Docker | `python -m flowforge_engine`. `ENGINE_ROLE` is `all` by default, which is one of each in one process, for development. |

## Limits of everything

Nothing grows with the amount of work, only with the number of workers.

| Limit | Setting | Default |
| --- | --- | --- |
| Steps at the same time, for each worker | `ENGINE_CONCURRENCY` | 4 |
| Messages in the memory of a worker | Its free places | At most 4 |
| Threads of handlers, also abandoned ones | Its places | 4 |
| Steps waiting in Redis | `ENGINE_DISPATCH_BACKLOG` | 20 |
| Runs in progress. Those that [only wait](retry-scheduling.md#parked-runs) for a retry don't count, and need [a place](retry-scheduling.md#places) when it is due. | `ENGINE_MAX_ACTIVE_RUNS` | 1,000 |
| Connections to PostgreSQL, for each worker | `ENGINE_DATABASE_POOL_SIZE` | 7: one for each place, and one each to claim, to renew and to report |
| Connections of the orchestrator | Fixed | 4: starting and waking, recovery and queueing for busy runs, the dispatcher, the leadership |
| Connections of the API | `DATABASE_POOL_SIZE` | 15 |
| Connections of each [scheduler](scheduling.md), if it runs | `DATABASE_POOL_SIZE` | 1 |

**PostgreSQL accepts 100 connections by default.** With the defaults that is enough for 11 workers: 11 × 7 + 4 + 15 = 96, and 97 with a scheduler. For more, raise
`max_connections`, or lower `ENGINE_DATABASE_POOL_SIZE`. A smaller pool only makes steps wait for a connection. A test runs
workers with more steps than connections.

A place is free again when its handler has really ended. A handler that exceeded its time keeps its place, because Python can't stop it:
see [what can be interrupted](node-execution.md#what-can-be-interrupted).

## Updating to a new version

1. **Migrations**, which Compose runs first.
2. **Workers.** They have to understand old and new messages, and know the new node types.
3. **Orchestrator**, which begins to send new messages.

In the wrong order nothing is lost. Steps wait until a worker understands them: see
[different versions](distributed-claiming.md#workers-that-differ). Workers can be replaced one after another without losing an attempt,
as long as their steps end within `ENGINE_SHUTDOWN_SECONDS`. A process that is older than a workflow, and doesn't know its types of nodes, leaves the runs of
it alone. So publish workflows with something new after everything was updated. For [format 2](phase-2c-readiness.md#updating) a switch and the registry make
sure of that.

**From milestone 2A**, the service `engine` became `orchestrator` and `worker`. Compose leaves the old container running until it is told
to remove it:

```bash
docker compose up --build --remove-orphans
```

An old engine that still runs does no harm, but it has a dispatcher of its own, doesn't know the leadership and repeats a lost step of an
unknown type. This was tried once, with one engine of 2A beside an orchestrator and two workers: all 31 runs succeeded and each of the 1,181 steps was
executed once. 146 of 1,327 messages were superfluous and refused.

## What more workers bring

| Kind of work | Effect |
| --- | --- |
| Many runs, or steps that take a while | Faster with every worker, until PostgreSQL or the processors are busy |
| One chain | Nothing. Only one step is ready at a time. With eight workers it is even up to 30 % slower than with one. |
| One large run with very short steps | Nothing. Each step changes the state of the run twice, under the lock on it. |

Measured on one machine with four cores, in steps per second. The [benchmark](../benchmarks/phase-2b.md) has all numbers.

| Load | 1 worker | 2 | 4 | 8 |
| --- | --- | --- | --- | --- |
| 40 chains with steps of 100 ms | 36 | 68 | 122 | 144 |
| 40 runs with 25 parallel steps that do nothing | 114 | 196 | 227 | 215 |
| One run with 1,000 parallel steps that do nothing | 118 | 122 | 112 | 104 |

## Proof

| Claim | Test |
| --- | --- |
| Four workers share one run, each step is executed once | `test_four_workers_share_one_run` |
| Many runs at once | `test_many_runs_at_the_same_time` |
| Fast workers don't wait for slow ones | `test_a_slow_worker_does_not_hold_up_a_fast_one` |
| One run with thousands of steps doesn't delay small ones | `test_a_large_run_does_not_delay_small_ones` |
| The limit of runs in progress | `test_no_more_runs_than_allowed_are_active` |
| Fewer connections than steps | `test_few_connections_are_enough` |
| The same with containers | `test_distributed_container.py`, and the [demonstrations](../demonstrations/phase-2b.md) |

Unless another file is named, they are in `tests/integration/test_distributed_workers.py`.
