# Execution leases

A lease says for how long an attempt belongs to a worker. It is how FlowForge notices that a worker disappeared, and **the only thing that decides
about it**. [Heartbeats](worker-heartbeats.md) don't.

## In `step_attempts`

| Column | Meaning |
| --- | --- |
| `attempt` | The number of the attempt. **It decides which result counts.** |
| `lease_owner` | Random ID of the worker process that claimed it. The [registry](worker-registry.md) has it too. |
| `lease_expires_at` | When others may give it up |
| `started_at` | When it was claimed |

All times come from the clock of PostgreSQL, so the clocks of the machines don't matter.

## Life of a lease

```mermaid
stateDiagram-v2
  [*] --> Held: claimed, 30 seconds
  Held --> Held: renewed every 10 seconds
  Held --> Ended: result saved, or run cancelled
  Held --> Expired: worker gone
  Expired --> Ended: a late result, if nobody took over
  Expired --> Lost: the orchestrator gives it up
  Lost --> [*]
  Ended --> [*]
```

- Renewal needs the same owner and an open attempt. If there is none, the step was cancelled or given up, and the
  worker stops waiting for it.
- A renewal is a transaction of its own and locks only the attempt, so it never waits for a decision about the run
  for long.
- A renewal counts from the moment it was asked for. If it had to wait for longer than the lease, the lease is over
  again when the answer arrives, and the worker knows that. The next renewal continues it, if nobody took over.
- If PostgreSQL is away, the worker keeps the result and tries again until its lease is surely over. It
  measures that with its own clock, starting **before** it asked for the lease, so it always gives up first.

## Fencing

A worker can stop for a minute, for example because its machine sleeps, and then continue as if nothing had
happened. Its lease is over, and another attempt may be running or finished. The attempt number protects the
newer one:

| The late result of attempt 1 arrives | What happens |
| --- | --- |
| Attempt 2 is running or has ended | Ignored, nothing is written |
| The run has ended | Ignored |
| Nobody has given up attempt 1 yet | It counts. The work is done, and throwing it away would only repeat it. |

The check happens under the lock of the run, together with saving the result. There is no moment between.

## Choosing the duration

A short lease continues sooner after a crash. A lease that is too short lets steps get lost although the worker is
only slow. 30 seconds survive two missed renewals. The limits are 1 second and 1 hour.
