# Retries: scheduling and storage

**Built in milestone 2C.2, and switched off**: only a workflow in format 2 uses it, and none can be created until [the switch](phase-2c-readiness.md#the-switch)
is opened. The parts for the [list of failures](dead-letter-management.md) were built in 2C.3 and need no switch. [Recovery runs](linked-recovery.md) were built in 2C.4, behind the same switch. The reasons and alternatives are in [decision
0011](../decisions/0011-retries-and-terminal-failures.md), R-3, R-6 and R-7.

Numbers from the [throwaway prototype](phase-2c-readiness.md#evidence) are marked. All others were [measured](../benchmarks/phase-2c2.md) with the real code.

| Part | Code |
| --- | --- |
| Saving a failure and what follows, waking, ending at the deadline | `save_failure`, `wake_runs` and `expire_run` in `packages/shared/flowforge_shared/runs.py` |
| Looking for what is due | `wake_due_steps`, `expire_next_run` and `continue_next_overdue_run` in `orchestrator.py` |
| Tables | Migrations `0005` and `0006` |

## The way of a retry

```mermaid
sequenceDiagram
  participant W as Worker
  participant K as Core
  participant P as PostgreSQL
  participant O as Orchestrator
  participant D as Dispatcher
  participant R as Redis
  W->>W: The node reports a temporary failure
  W->>P: Begin, lock the run
  W->>K: Code, policy, retries, elapsed time, random number
  K-->>W: Wait 7.3 s
  W->>P: One statement: attempt closed, step waiting with its time, event
  W->>P: Commit. The place is free for other work.
  Note over P: Nobody holds a place,<br/>a thread, a lease or a message.
  O->>P: Every 0.5 s: which steps are due?
  O->>P: Begin, lock their runs if nobody else has them
  O->>K: Wake these steps
  O->>P: One statement: steps ready, times emptied, events
  O->>P: Commit
  D->>P: Which ready steps haven't been sent?
  D->>R: Send
  R-->>W: Any worker gets the message
  W->>P: Claim, with the next attempt number
```

From "ready" on, a retry is like every other step. **Stream, claim and sweep didn't change**, because they only look at steps that are `ready`. The dispatcher
leaves out [parked runs](#parked-runs).

## Requirements and options

| Requirement | Index in PostgreSQL (recommended) | Sorted set in Redis | Timers in memory | Separate service |
| --- | --- | --- | --- | --- |
| Survives the loss of Redis | Yes | Only if it is rebuilt from PostgreSQL | Yes | Depends on where it stores |
| Survives a restart of the orchestrator | Yes, nothing to do | Yes | Only if they are rebuilt from PostgreSQL | Yes |
| Survives an interruption of PostgreSQL | Yes. What became due is found afterwards. | Yes, but it can't be carried out before | Yes, the same | Yes, the same |
| One clock | PostgreSQL | Redis or the client: a second one | Each process has its own | One more |
| Can't disagree with the state of the step | Yes: one row | No: two stores without a common transaction | No | No |
| Exactness | 0.5 s | Milliseconds | Milliseconds | Depends |
| Cost with 100,000 waiting steps | Under 0.1 ms for each question | Memory in Redis | Memory in one process | One more process, connection and leadership |
| New code | One query and one statement | Both, and the rebuilding | Both, and the rebuilding | All of that, and its operation |

Whatever is faster needs the first option anyway, as the way back after a loss.

## Finding what is due

```sql
SELECT run_id, (SELECT parked FROM runs WHERE id = run_id) FROM steps
WHERE state = 'waiting' AND retry_at <= now() AND run_id <> ALL(:others)
    AND (SELECT deadline_at IS NULL OR deadline_at > now() FROM runs WHERE id = run_id)
ORDER BY retry_at LIMIT 100;
```

`:others` are the runs that [somebody else uses](#runs-that-are-always-locked) and those that [can't be read](execution-engine.md#a-run-that-cant-continue). A run
whose deadline has come isn't woken, because it is about to end.

It uses `ix_steps_retry_at`, which contains only waiting steps. From the prototype:

| Waiting steps | Time | Size of the index |
| --- | --- | --- |
| 10,000 | 0.06 ms if few are due, 0.09 if at least 100 are | 0.5 MB freshly built, 0.9 after being filled in random order |
| 100,000 | The same | 4.9 and 8.9 MB |

**One clock:** PostgreSQL writes the time and compares it, so the clocks of workers and orchestrators don't matter.

| Where | Function | Why |
| --- | --- | --- |
| Saving `retry_at` | `clock_timestamp() + delay` | The transaction may have waited for the run. `now()` would be its beginning. |
| Looking for due steps | `now()` | It stays the same during a query, so the index can be used. With `clock_timestamp()` the same query took 11 ms. At worst, a step is found one round later, never too early. |

If someone sets the clock of the server, retries come earlier or later by as much. The same is true for leases today.

## Making steps ready

The active orchestrator does one piece of each kind of work in every round: a deadline, waking, the check after a start, and starting a run. Waking:

1. Find up to 100 due steps. For those in parked runs, count the [free places](#places). Lock the runs with `SKIP LOCKED`.
2. Read again which steps of these runs are waiting and due.
3. Ask the core. It needs no definition for this, like a cancellation.
4. Save everything with one statement: steps `ready`, `retry_at` and `dispatched_at` emptied, `parked` off, one event for each step.
5. Commit, and wake the dispatcher.

If it found 100, and there was a place for all of them, it looks again at once. The prototype showed why 100:

| 10,000 due steps | Transactions of | Speed | One transaction |
| --- | --- | --- | --- |
| In 10,000 runs | 1 run | 303 steps/s | 3 ms |
| | **100** | **5,895 steps/s** | **17 ms, slowest 50 ms** |
| | 1,000 | 8,697 steps/s | 115 ms |
| In one run | 100 steps | 11,114 steps/s | 9 ms |
| | 1,000 steps | 19,130 steps/s | 52 ms |
| | All | – | 626 ms, during which nobody else can change that run |

100 is much faster than 1, and still short enough for a cancellation that has to wait for it. The real code makes 10,000 steps ready in 1.1 to 1.8 seconds, with
9 to 14 ms for the median transaction.

**Only this transaction and the [deletion of old runs](retention.md) lock several runs.** [Every other one](transaction-boundaries.md#when-several-transactions-lock) locks a single
run, so that nothing can deadlock. This one never *waits* for a run: it takes those that are free. Whoever doesn't wait can't be part of a
deadlock.

### Places

At most `ENGINE_MAX_ACTIVE_RUNS` (1,000) runs are active. Waking makes a [parked run](#parked-runs) active, so it needs a place like a new run that starts. If all are taken, the step goes on waiting
although it is due. This is [decision 0012](../decisions/0012-fairness-after-an-outage.md), built in 2C.5.

- **While new runs wait as well, each kind gets half of the places that become free**, one by one. New runs start one at a time, so the orchestrator remembers how many more the parked ones have had, and
  leaves the rest for new ones. Whoever is alone gets everything, and owes nothing to those who come later.
- **A run that is active anyway needs no place** for its retry. If there are so many due steps of parked runs that a search doesn't reach it, a second search looks only into active runs, at most twice
  a second.
- The number is only in memory. A new orchestrator begins with zero.
- **The limit can be passed by a few runs** in one case: a parked run [that others use all the time](#runs-that-are-always-locked) is woken when it is its turn, without asking for a place.
- While fewer runs are active, nothing changes: a due step becomes ready at once.

### Runs that are always locked

`SKIP LOCKED` has a weakness: a run that is constantly in use may be skipped again and again. This was found for lost attempts in the accepted code of
2B, and is corrected there: [F-24](../reviews/f24-lock-starvation.md). PostgreSQL's
[documentation](https://www.postgresql.org/docs/17/sql-update.html) names the same problem, and asks for a last step without `SKIP LOCKED`.

So if something is due but its run is locked, the orchestrator waits for that **one** run, for a second at most, and holds nothing else meanwhile.
PostgreSQL puts it into the queue for the lock, so it gets its turn. If a second wasn't enough, the next wait may take 2.5 seconds. Lost attempts, due
retries and deadlines all follow [these rules](transaction-boundaries.md#when-a-run-is-always-in-use).

The waiting happens in the loop of the recovery, so that new runs and other retries never wait for it, and no further connection is needed. The list of these
runs is only in memory, as a hint: after a restart, the next search finds them again. The log says `Due postponed` each time a wait was too long.

## Parked runs

A run is **parked** if at least one of its steps is waiting, and none is ready or running. Nobody can do anything for it before the next time has
come. The core works that out, and `runs.parked` is saved by the same statement as the event that changes it.

| From the prototype | Without the flag | With the flag |
| --- | --- | --- |
| `ENGINE_MAX_ACTIVE_RUNS` (1,000) | 1,000 waiting runs would keep **every** new run from starting | They don't count |
| Dispatcher, with 100,000 waiting runs | 0.3 ms, but 137 ms while the statistics of PostgreSQL are out of date | 0.3 ms in both cases |

- When its step is woken, a run counts again. That is why it needs [a place](#places) for that.
- Parked runs can be cancelled, and their deadline counts.
- An orchestrator that becomes active checks the flag of all runs with two queries, which take 0.1 s together with 100,000 waiting runs. The check by the core, one
  run after another, leaves parked runs out. It costs 8 ms for each run, so it would take 14 minutes for 100,000. A wrong flag is corrected and
  written to the log as an error.

## Storms and fairness

Three things keep many retries from hurting a service or other workflows:

1. **Jitter** spreads them. After a simulated outage with 10,000 steps, the busiest second had [248 calls](retry-policy.md#why-full-jitter) instead of
   10,000.
2. **The backlog** stays at 20 steps in Redis, whatever is ready in PostgreSQL.
3. **The rank** gives each run one turn before any gets a second.

Two things keep them from stopping new runs, and new runs from stopping them:

1. **[Places](#places)**: both kinds get every other one.
2. **[Turns](dispatch-reconciliation.md#which-steps-first)**: the dispatcher sends a step that is tried again and any other one in turn.

Both are needed. New runs that start but wait behind the storm for their second step gain nothing, and neither do those that would have their turn but can't start.

| What becomes due at once | What others notice |
| --- | --- |
| 10,000 steps of one run | Hardly anything. That run gets one place at a time. |
| One step each in 10,000 runs | **Hardly anything.** With four workers, all of them have ended after about 70 seconds. [Small runs](../benchmarks/phase-2c5.md#storm) that are created meanwhile take 0.6 seconds, and at most 1. Before 2C.5 it was 35, and up to 68. |

The second case needs more than one failing service, because jitter spreads those. It happens **after an outage of FlowForge itself**: whatever became
due in the meantime is due at once then.

This is the fairness that FlowForge has: between runs, and between retries and everything else. Not between workflows or people.

**What still waits:** after its retry, a run is an ordinary one. If many of them have several steps left, a new run waits for one turn of those that are active, at most 1,000. With 3,000 runs of four more
steps each, a small new run [took](../benchmarks/phase-2c5.md#runs-with-several-steps) 7 to 8 seconds in the middle and up to 12.5. Before, it was 47, and up to 95.

**There is no limit for each service.** Ten workflows that call the same service each have their own policies, and together they may still be too
much. That belongs to the connectors, which know the service.

## Deadlines

```sql
SELECT id FROM runs
WHERE state = 'running' AND deadline_at <= now() AND id <> ALL(:others)
ORDER BY deadline_at LIMIT 1;
```

Then the run is locked, if nobody else uses it. Otherwise it gets [its turn](#runs-that-are-always-locked) like a due retry. In the same transaction, and
without the definition: the run is `failed` with `deadline_exceeded`, all steps and attempts that haven't ended are
`cancelled`, and the event `run_expired` is saved. This is the code of cancelling with another ending. It is one run for each transaction, and one in
each round.

## Database

Each milestone adds what it needs with a migration of its own: 0005 in 2C.2, 0006 in 2C.3 and 0007 in 2C.4. **0001 to 0004 stay as they are.**

```mermaid
erDiagram
  workflow_versions ||--o{ runs : "executed by"
  runs ||--o{ steps : has
  steps ||--o{ step_attempts : "started as"
  runs ||--o{ run_events : records
  runs ||--o| run_reviews : "is investigated in"
  runs {
    boolean parked "new"
    timestamptz deadline_at "new"
    text error_code "new"
    uuid recovers_run_id "new: the run that this one continues"
    uuid origin_run_id "new: the first run of the chain"
    text idempotency_key "now optional"
  }
  steps {
    text state "new values: waiting, reused"
    smallint retries "new"
    timestamptz retry_at "new"
    uuid reused_from_run_id "new: the run that has the result"
  }
  step_attempts {
    text outcome "new value: retry_scheduled"
    text error_code "four new values"
    text final_reason "new"
  }
  run_events {
    text type "three new values"
  }
  run_reviews {
    uuid run_id "new table"
    text status
    text note
    timestamptz updated_at
  }
```

| Table | New | Rule that PostgreSQL enforces | In |
| --- | --- | --- | --- |
| `steps` | `retries`, 0 for all existing rows | Not negative, and never more than `attempt` | 2C.2 |
| | `retry_at` | Filled exactly while the step is `waiting` | 2C.2 |
| | `reused_from_run_id` | Filled exactly if the step is `reused` | 2C.4 |
| `step_attempts` | Outcome `retry_scheduled` | Has an error, like `failed` and `lost` | 2C.2 |
| | `final_reason` | Only with the outcome `failed`. Empty for attempts from before 2C. | 2C.2 |
| | Codes `dependency_unavailable`, `rate_limited`, `service_failed`, `authentication_failed` | | 2C.2 |
| `runs` | `parked`, false for all existing rows | Only while the run is `running` | 2C.2 |
| | `deadline_at`, filled when the run starts | | 2C.2 |
| | `error_code` | Only `deadline_exceeded`, and only if the run has failed | 2C.2 |
| | `recovers_run_id` | Refers to a run, and is unique: one recovery for each run | 2C.4 |
| | `origin_run_id`, the first run of the chain | Filled exactly if `recovers_run_id` is | 2C.4 |
| | `idempotency_key` may be empty | Only for recovery runs, and always for them | 2C.4 |
| `run_events` | `step_retry_scheduled`, `step_retry_due`, `run_expired` | | 2C.2 |
| `workers` | `schema_versions`, `{1}` for old workers | | 2C.2 |
| `run_reviews` | New table for the [work of people](dead-letter-management.md#reviews) | One row for each run. Deleted together with the run. | 2C.3 |

| Index | Columns, only for | For | In |
| --- | --- | --- | --- |
| `ix_steps_retry_at` | `retry_at, run_id, node_id`, waiting steps | Due retries | 2C.2 |
| `ix_runs_deadline` | `deadline_at`, running runs with a deadline | Deadlines | 2C.2 |
| `ix_runs_claim`, changed | As today, running runs that aren't parked | Dispatcher, and the limit of active runs | 2C.2 |
| `ix_steps_ready`, changed. Not in the design. | `dispatched_at`, ready steps that were sent | Dispatcher: [see there](dispatch-reconciliation.md#cost) | 2C.2 |
| `ix_runs_failed` | `finished_at, id`, failed runs | List of failures | 2C.3 |
| `ix_step_attempts_failed` | `run_id, node_id`, failed attempts | Which steps of a run failed | 2C.3 |
| `ix_step_attempts_failed_code` | `error_code, run_id`, failed attempts | Filter by code | 2C.3 |
| `st_step_attempts_failure`: statistics, not an index. Not in the design. | `outcome, error_code, final_reason` | Filter by code and reason: [see there](dead-letter-management.md#cost) | 2C.3 |
| `uq_runs_recovers_run_id` | `recovers_run_id`, if filled | One recovery for each run | 2C.4 |

All of it together took 0.6 s with 100,000 runs, 500,000 steps and 1.2 million events. The tables are locked meanwhile. Existing rows keep their
contents, and nothing is deleted.

What isn't saved, because it follows from the rest: the number of lost attempts, and a table of failures.

## What is saved together

Every row is one transaction, and the change itself one statement. Whoever changes a run holds its lock, and the core decides, as today.

| Operation | Who, and what it locks | Saved together | If the process dies before the commit |
| --- | --- | --- | --- |
| **Record a failure, close the attempt and schedule the retry** | Worker: the run | Attempt with `retry_scheduled`, code and message. Step `waiting`, `retries` + 1, `retry_at`. `parked`. Event `step_retry_scheduled`. | Nothing is saved. The lease ends, and the attempt counts as lost. |
| **Record a failure for good** | Worker or orchestrator: the run | Attempt with `failed`, code and final reason. Step `failed`. All pending, ready and waiting steps `cancelled`. The run as `failed`, if nothing is in progress. Event `step_failed`. | The same |
| **Make waiting steps ready** | Orchestrator: up to 100 runs, without waiting | Steps `ready`, `retry_at` and `dispatched_at` emptied. `parked` off. One event `step_retry_due` for each. | Nothing is saved. They are still due. |
| **Cancel a run that waits** | API: the run | As today, and `retry_at` emptied, `parked` off | Nothing is saved. The client gets an error and asks again. |
| **End a run at its deadline** | Orchestrator: the run | Run `failed` with `deadline_exceeded`. Open steps and attempts `cancelled`. Event `run_expired`. | Nothing is saved. The next round finds it again. |
| **Record a lost attempt** | Orchestrator: the run, then the attempt | As today. `retries` stays the same. | As today |
| **Create a recovery run** | API: the workflow, shared. The original run isn't locked. | Run with both links, all steps, event `run_created` | Nothing is saved. Asking again is harmless. |
| **Change a review** | API: that row. The run isn't locked, because a failed run never changes. | The row | Nothing is saved |

- **Decision and effect can't be separated.** There is no moment in which an attempt is closed, but its step neither waits nor has failed.
- **The original run isn't locked for a recovery**, because a terminal run never changes. In the prototype, locking it led to deadlocks with the
  orchestrator, because PostgreSQL checks the link again when the new run changes. The unique index is enough.
- `packages/core` stays the only place with rules about states. `save_event` and `cancel_run` save what it decided, and one new function wakes many
  runs at once. The core gets the [elapsed time and the random number](retry-state-machine.md#who-supplies-what) from outside.

## When something fails

| What happens | Result |
| --- | --- |
| The worker disappears before it could save the failure | Nobody knows of the failure, so the attempt is lost when its lease ends. It counts for the limit of lost attempts. |
| PostgreSQL is away when the failure should be saved | The worker tries until its lease is over, as today. Then the same as above. |
| The answer of PostgreSQL gets lost, and the worker reports again | Duplicate. The first time counts. |
| **PostgreSQL is away while steps wait** | Nothing is lost. What became due in the meantime is due at once afterwards. |
| **Redis is restarted or emptied during a delay** | Nothing: it doesn't know about waiting steps. Steps that become ready are sent when it is back. |
| The message about the retry gets lost | The sweep sends it again after 30 s, as for every other step |
| **The orchestrator is restarted** | Nothing is restored, because nothing was in its memory. Due steps are found in the first round. |
| No orchestrator is active | Due steps wait. In the tests of 2B, a standby took over 0.4 s after a kill and 8.8 s after a freeze. |
| It dies while waking 100 runs | All or none of them were woken |
| It dies while due runs wait for a place | The next one finds them, and counts the places itself |
| Two orchestrators are active for a moment | Each run is locked by one of them. The other one skips it, or finds nothing due any more. |
| A run is cancelled while its step is being woken | One of them waits for the other: see [state machine](retry-state-machine.md#what-waiting-means-for-everything-else) |
| An old message about an earlier attempt arrives while the step waits | The claim is refused, because the step isn't ready |
| Thousands of steps are due at once | Batches of 100, while there are [places](#places), then the normal backlog: see [storms](#storms-and-fairness) |
