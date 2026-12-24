# Dispatcher ownership

One orchestrator, with its dispatcher, is active at a time. Others may wait as a standby. The code is
`services/engine/flowforge_engine/leadership.py`.

## Why only one

**Not for safety.** Every change of a run is decided under the lock on it, and a second message about a step is refused. Several
active dispatchers only waste work. In milestone 2A each engine had one. With four engines and 1,000 steps, workers tried to claim each step
2.4 times instead of once. That was one of the two reasons why four engines were slower than one. The other was
[loading the state](execution-engine.md#the-cache).

So the leadership has to be good, not perfect. A short overlap costs a few messages, and nothing else.

## The lock

PostgreSQL has *advisory locks*: a lock on a number, without a table. The orchestrator holds the number `0x466C6F77` with a connection that it uses
for nothing else.

```mermaid
stateDiagram-v2
  [*] --> Standby
  Standby --> Standby: lock is taken, ask again after 0.5 s
  Standby --> Active: pg_try_advisory_lock succeeded
  Active --> Active: every 3.3 s, "do I still hold it?"
  Active --> Ending: told to stop
  Ending --> [*]: loops ended, lock released
  Active --> Standby: connection or lock lost, or no answer for 10 s
```

| Requirement | How |
| --- | --- |
| One active at a time | PostgreSQL gives the lock to one connection |
| Free after a crash | The lock belongs to the connection. When the process ends, however it ends, its connection closes. |
| Free if the process can't be reached any more | `idle_session_timeout` of this one connection: PostgreSQL ends it after `ENGINE_LEADER_SECONDS` (10) without a question |
| A frozen or separated process knows that its time is over | It counts from **before** each question. Before every pass, `Term.check()` compares the clock, so it gives up before PostgreSQL does. |
| No connection is left behind | The term closes it at its end, in every case. A test takes the leadership 20 times and counts them. |
| No stale ownership | Nothing is written down. There is no row that says who the leader is, and that could be wrong. |
| Independent of Redis | Redis isn't involved. Without it, the active one stays active and waits for Redis. |

**The question asks for the lock itself**, in `pg_locks`, not only whether PostgreSQL answers. A proxy such as PgBouncer may silently give the
session another connection, which doesn't hold the lock. Then the term ends. Behind such a proxy with transaction pooling, no
orchestrator would stay active. Connect the orchestrator directly.

Each term begins with an empty memory: nothing that was remembered about runs is used again, because another one may have changed all of
them. After it became active, the orchestrator checks all unfinished runs once.

## How long a change takes

| What happens to the active one | Another one is active after |
| --- | --- |
| It is told to stop | Its loops end first, for at most 2 seconds. Then at once, plus up to 0.5 s until the standby asks. |
| It crashes or is killed | Up to 0.5 s |
| Its connection is ended by PostgreSQL | It notices at once. It or another one continues within 0.5 s. |
| PostgreSQL restarts | As soon as PostgreSQL accepts connections, plus the pause of up to 5 s |
| The network between them disappears, or its machine stops | Up to 10 s |
| The process is frozen, and continues later | Up to 10 s. When it continues, it does nothing more before it has the lock again. If it held [locks on runs](transaction-boundaries.md#when-a-transaction-doesnt-end), PostgreSQL releases them after the same time. |

**Meanwhile the workers go on.** They finish their steps, save results and claim everything that is already in Redis. Only new runs, new
messages and the recovery wait. [Demonstration H](../demonstrations/phase-2b.md) shows it.

## If two were active after all

For example because the process was frozen between the check and sending. Or because its whole machine slept: the clock that the term uses
stands still meanwhile, so it may act for up to 3.3 seconds until its next question. It can't corrupt anything:

| It would | What protects |
| --- | --- |
| Send steps a second time | Each attempt is claimed once. The copy is refused as a `duplicate`. |
| Start a run a second time | The lock on the run. The second one sees that it is running, and takes another. |
| End an attempt a second time | The same lock, and the attempt number |
| Record `dispatched_at` too late | Only for the attempt that was sent |

A test runs two dispatchers all the time, as if the leadership had failed completely. Each step is executed once.

## Settings

| Variable | Default | Meaning |
| --- | --- | --- |
| `ENGINE_LEADER_SECONDS` | 10 | How long an active orchestrator that can't be reached keeps the leadership. At least twice `ENGINE_POLL_SECONDS`. |

## What can be seen

- `orchestrator_active` in the [operational API](../api/operations.md) asks PostgreSQL for the lock.
- The log says `Became the active orchestrator`, and `No longer the active orchestrator` with the reason `stopped`, `connection_lost` or `lock_lost`.
- `pg_stat_activity` shows the connection as `flowforge-leadership`.
- A standby counts as healthy, because it is ready to take over.

## Alternatives

| Instead of | Why not |
| --- | --- |
| A row with an owner and an end, like the leases of steps | Needs a table, renewals and its own rules for the clocks, for the same result. After a crash, others would have to wait for the end. |
| A lock in Redis | Losing Redis would mean losing the leadership. And it wouldn't be needed for safety there either. |
| Raft, etcd, ZooKeeper | Another service to operate, for something that isn't a question of safety |
| No leadership, several dispatchers | Measured in 2A: more messages, refused claims, and slower with every engine |
| Splitting the runs between dispatchers | More throughput for sending. Sending isn't what limits FlowForge. |

## Proof

In `tests/integration/test_distributed_leadership.py`, with real processes:

| Claim | Test |
| --- | --- |
| Two start together, one becomes active | `test_two_orchestrators_that_start_together` |
| Another one takes over, after `SIGTERM` and after `SIGKILL` | `test_another_one_takes_over` |
| No connection is left behind | `test_leading_many_times_leaves_no_connections` |
| PostgreSQL ends the connection | `test_the_connection_is_ended_by_postgresql` |
| The network disappears: never two at the same moment | `test_nobody_leads_twice_when_the_network_is_gone` |
| A short interruption changes nothing | `test_a_short_interruption_changes_nothing` |
| A frozen process comes back | `test_a_frozen_orchestrator_returns_after_another_one_took_over` |
| Redis is away, or restarts while steps are sent | `test_leadership_does_not_need_redis`, `test_redis_restarts_while_steps_are_sent` |
| Two active dispatchers | `test_two_active_dispatchers_only_waste_messages` |
| A proxy swaps the connection | `test_a_proxy_that_swaps_the_connection_ends_the_term` |
| The time counts from the question, and nothing begins after its end | `services/engine/tests/test_leadership.py` |
