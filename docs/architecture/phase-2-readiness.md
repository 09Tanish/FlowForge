# Phase 2 readiness and proposed architecture

**This is the proposal from the end of Phase 1, kept as it was.** The owner accepted P2-1 to P2-9 with clarifications on
2026-12-23: [decision 0009](../decisions/0009-redis-delivery.md) counts, not this page. Milestones 2A ([delivery](redis-delivery.md)) and
2B ([distributed workers](distributed-workers.md)) are implemented. The scheduler became milestone 2E. The rest hasn't been built.

## What Phase 1 provides

| Needed for distributed execution | State | Proof |
| --- | --- | --- |
| Exclusive claims with several engines | Works, not supported for operation yet | `test_many_runs_with_several_engines` |
| Fencing by attempt number | Works | `test_a_late_result_never_replaces_a_newer_one` |
| Recovery with leases | Works | [Crash recovery](crash-recovery.md#proof) |
| `dispatched_at` and its index on ready steps | In the schema since `0002`, unused until 2A. It is emptied when a step has to be sent again. | `test_a_lost_step_has_to_be_sent_again` |
| Orchestrator and worker that never call each other | Works, in one process | [Execution engine](execution-engine.md) |
| Whether several workers bring anything | **Many runs: 65 → 149 steps per second with four. One large run: nothing.** | [Load](../benchmarks/phase-1-load.md#several-engine-processes) |

**Before the first message is sent:** F-17 has to be corrected. Today one Redis command can block for 26 seconds. (Corrected in
milestone 2A.)

## The proposal in short

```mermaid
sequenceDiagram
  participant O as Orchestrator
  participant P as PostgreSQL
  participant R as Redis Streams
  participant W as Worker, any number
  Note over O,P: A result was saved. The next steps are ready.
  O->>P: Which ready steps weren't sent, or too long ago?
  O->>R: XADD run, node, next attempt
  O->>P: dispatched_at = now
  R->>W: XREADGROUP, only as many as there are places
  W->>P: Claim this attempt: StepStarted, lease, commit
  W->>R: XACKDEL
  alt The claim was accepted
    W->>W: Execute, and renew the lease
    W->>P: Save the result and what follows
  else Taken, cancelled or outdated
    Note over W: Forget the message
  end
```

A message is only a **hint** that a step may be ready. It has the ID of the run, the node and the attempt, and no data.
PostgreSQL decides whether the hint is still true, with the same claim as today.

## What happens when

| Situation | Answer |
| --- | --- |
| **Redis loses all messages** | Steps in progress continue, as their leases are in PostgreSQL. Ready steps still have an old `dispatched_at`, and the sweep sends them again. Workers create the consumer group again. Nothing is lost, only delayed by the interval of the sweep. |
| **A worker gets a message twice** | The first claim changes the step from ready to running. For the second one the core answers `duplicate` or `late`. **Then nothing may be executed.** The message is acknowledged. |
| **PostgreSQL commits, then Redis fails** | `dispatched_at` stays empty, and the sweep sends the step later. The other order, sending before the commit, is forbidden: a worker could look before the step is ready. |
| **Redis has it, then `dispatched_at` can't be saved** | The step is sent again. A duplicate, see above. |
| **Redis delivers after a cancellation** | The claim finds a cancelled step and is refused. Acknowledged, nothing executed. |
| **Several workers claim the same step** | They take turns on the lock of the run. The first wins. The unique index on open attempts is the second protection. |
| **A worker dies before its claim** | The message stays unacknowledged. Another worker takes it over after a few seconds (`XREADGROUP … CLAIM`, in Redis since 8.4). If Redis loses that too, the sweep helps. |
| **A worker dies after its claim** | The message is gone, and only the lease counts. The orchestrator ends the attempt as today. |
| **A message can't be read** | Logged and acknowledged. The sweep sends a correct one if the step is still ready. |

**Dependencies stay correct** because no order is expected from Redis. A step is only sent once it is `ready`, the core
makes it ready only when everything before it has ended, and both are decided under the lock of the run. Messages may
arrive in any order, late or repeatedly.

## Decisions to take

### P2-1 A worker acknowledges after its claim, not after the result

| Option | For | Against |
| --- | --- | --- |
| **A. After the claim is committed** (recommended) | Each state has one owner: before the claim Redis and the sweep, after it the lease. A long step needs no care in Redis. | Differs from the current [diagram](service-responsibilities.md) |
| B. After the result | Common in tutorials | Two timers for one step: Redis would hand out a long step again while its lease is still valid. Every step would have to be renewed in both places. |

A still fulfils "state is saved before a task is acknowledged", because the claim is that state.

**Risk:** a worker that acknowledges before its commit would lose the hint. The sweep would find the step, only later.

### P2-2 The orchestrator sends, and a sweep repeats

As decided in [0003](../decisions/0003-step-row-records-dispatch.md): send, then write `dispatched_at`. The sweep looks for ready
steps that were never sent, or longer ago than 30 seconds.

| Option | For | Against |
| --- | --- | --- |
| **A. Only the sweep sends**, woken up at once by new ready steps (recommended) | One way for normal and lost messages, so it is always tested | A short delay |
| B. Whoever saves a result also sends the next steps | Fastest | Every worker needs the code and the failure cases of sending |
| C. An outbox table | Well known | Doesn't notice an emptied Redis, as 0003 says |

**Risk:** if workers are busy for longer than the interval, steps are sent again and again. Backpressure (P2-5) limits that.

### P2-3 Retries are something else than lost attempts

| | Lost attempt | Retry |
| --- | --- | --- |
| What happened | The worker disappeared. Nobody knows how far it got. | The node reported a failure |
| Who notices | The lease | The worker |
| Repeated | At once, three starts at most. Never if the node isn't `repeatable`. | After a delay, as often as the workflow says |
| Counted by | Its own counter | Its own counter |

Both use the next attempt number, so fencing stays as it is. Proposed for retries:

- **Settings for each node:** the number of attempts, first and longest delay. The default is **no retry**, as today.
- **Delay:** a random time between 0 and `min(longest, first × 2ⁿ)` ("full jitter"), so that many steps don't come back
  together. The shell calculates it and passes it to the core, which has no random values.
- **Which failures:** each code says whether trying again can help. `timeout` and `node_failed` can. `invalid_input_type`
  can't. A handler may say so itself.
- **State:** a step that waits is a new state, `waiting`, with a time. The sweep makes it ready.

| Option | For | Against |
| --- | --- | --- |
| **A. New state `waiting`** (recommended) | Visible for people. "Ready" keeps meaning "may start now". | A change of the state machine and a migration |
| B. `ready` with a time in the future | Smaller | Every query for ready steps must not forget the time |
| C. Delays in Redis | No polling | Redis would hold something that must not be lost |

**Risk:** settings in the workflow need `schema_version` 2. Published versions with version 1 have to keep working.
A `timeout` may have had effects outside, so a node that isn't `repeatable` must not be retried after it.

### P2-4 Dead letters are failed steps in PostgreSQL

| Option | For | Against |
| --- | --- | --- |
| **A. No second place** (recommended): a step that failed for good is the dead letter. The API lists them, and a person can start a **new run** from there. | One truth. A finished run is never opened again. | The new run has to take over the results of the old one, with a link to it |
| B. A stream for dead letters in Redis | Common | Would be lost with Redis, and repeats what PostgreSQL knows |
| C. Opening the failed run again | Simple for users | Breaks the rule that an ended run stays ended |

### P2-5 Backpressure

- A worker reads only as many messages as it has free places. Abandoned handlers count, as today.
- The orchestrator stops sending while more than a set number of messages waits. Ready steps wait in PostgreSQL, which
  has room, and are taken from the runs in turn, so that fairness stays.
- A limit for the runs in progress, so that thousands of new runs don't all start at once.

**Risk:** a stream is first in, first out. Fairness between runs only holds if few messages are waiting. **This needs a
test like the one of today.**

### P2-6 Processes, heartbeats and stopping

- **One orchestrator, any number of workers**, as [0005](../decisions/0005-one-engine-process-in-phase-1.md) planned. A second
  orchestrator does no harm, because it locks what it changes, and can stand by.
- **Heartbeats** in a table `workers`: version, places, last sign of life. They are for people and metrics. **Only leases decide
  about recovery**, so a wrong heartbeat can't cause a second execution.
- **Stopping:** read nothing new, finish the steps in progress within the limit, give messages back that weren't claimed
  (`XNACK`, in Redis since 8.8, or simply let them time out), leave the rest to the leases.
- **Different versions during a deployment:** a worker that doesn't know a node type must not claim it. Phase 1 sets
  such runs aside for a minute.

### P2-7 Idempotency

- A handler gets a key that is the same for all attempts of a step: run ID and node ID. Connectors send it to services
  that support one.
- Creating runs has its key already.
- `XADD` has its own protection against duplicates since Redis 8.6 (`IDMP`). **Recommendation: don't rely on it.** Duplicates
  are harmless here, and it would not cover the other causes.

### P2-8 Metrics

Waiting and running steps, age of the oldest ready step, duration and result by node type, retries, lost attempts,
messages waiting in Redis, busy places, workers alive.

| Option | For | Against |
| --- | --- | --- |
| **A. A `/metrics` endpoint in the Prometheus format, without Prometheus itself** (recommended) | Testable now, and Phase 5 only has to collect it | One dependency |
| B. Everything in Phase 5 | Less work now | Distributed problems can't be measured when they are introduced |

### P2-9 One large run stays at about 46 steps per second

The lock on the run is the reason, and it is also what keeps decisions correct. **Recommendation: accept it in Phase 2**, reduce the
statements in the transaction, and measure again. Saving several results of one run together is the next step if a real
workflow needs it.

## Isolation of connectors and foreign code

Today handlers are trusted code of FlowForge that only calculates. They run in threads, which
[can't be interrupted](node-execution.md#what-can-be-interrupted). Two later kinds of nodes need more:

| | Built-in (now) | Connectors, such as HTTP (Phase 4) | Code from users (Phase 4 or later) |
| --- | --- | --- | --- |
| Trust | Our code | Our code, foreign answers | None |
| Boundary | Thread | **A child process for each place**, which is reused | **A container or a virtual machine for each execution** |
| Hard end | The whole engine | End the child process. Only this step is affected. | Remove the container |
| Database access | None | None. The child has no connection and no password. | None |
| Credentials | None | Only those of this step, for this step | Only if the workflow allows it |
| Network | None | Yes, but not to internal addresses | None, unless allowed |
| Memory and CPU | Limits on data | Limits of the operating system for the child | Limits of the container |

The worker stays outside: it claims, loads the data, passes it over a pipe as JSON, waits, checks the answer with the
same rules as now, and saves. `execute_node` already has this shape, without a database, with JSON in and JSON out.
**A child process alone isn't a protection against malicious code**, only against hanging and crashing. For code from
users, container and seccomp settings, or something stronger such as gVisor, need their own security review.

## Proposed milestones

Each one is a pull request, and has to be accepted before the next.

| | Contents | Shows |
| --- | --- | --- |
| **2A Delivery** | F-17. Messages, sweep, consumer group, claim by message. Still one process. | Emptying, stopping and freezing Redis at any moment loses no run |
| **2B Workers** | Orchestrator and worker as separate processes, several workers, heartbeats, backpressure, stopping | Killing workers under load. More runs per second with more workers. Fairness. |
| **2C Retries** | Policies, `waiting`, delays, codes that can be retried, failed steps as dead letters. `schema_version` 2. | A node that fails twice and then succeeds. No retry storm. |
| **2D Operation** | Metrics, limits for runs in progress, long tests with random failures, acceptance | A test over hours, and the numbers of this page again |

The scheduler is listed for Phase 2 in [service responsibilities](service-responsibilities.md), but wasn't in the owner's
latest list. **It needs a decision**: a fifth milestone, or later.
