# 0009: How Redis delivers steps, and the rules for Phase 2

Status: the principles P2-1 to P2-9 were accepted by the owner on 2026-12-23. How milestone 2A implements them
was accepted on the same day, including that runs wait while Redis is away. Replaces the first point of
[0002](0002-postgres-hands-out-work-in-phase-1.md): from now on Redis Streams hands out steps. Implements
[0001](0001-postgres-truth-redis-delivery.md) and [0003](0003-step-row-records-dispatch.md), which stay as they are,
with one clarification of 0001 in P2-1.

## Context

Phase 1 proved the engine with PostgreSQL alone. Several workers need a way to receive work without all of them
searching the same tables. Redis may lose everything at any moment, may deliver twice, late or in the wrong order, and
may simply not answer.

## Accepted principles

| | Decision |
| --- | --- |
| P2-1 | **Acknowledge after the claim.** A delivery is acknowledged only after a successful commit of the claim in PostgreSQL, or the confirmed permanent rejection of an invalid or obsolete message. Before the claim Redis and the reconciliation are responsible, after it the lease. 0001 said "commit a result before acknowledging its task". The saved claim now takes the place of the result. |
| P2-2 | **One dispatch mechanism**, which is woken up at once and also looks regularly for ready steps |
| P2-3 | **Reported failures and lost attempts are different things**, with separate logical counters. Delays of retries are saved in PostgreSQL. Milestone 2C. |
| P2-4 | **Failed steps in PostgreSQL are the dead letters.** There is no second place for them. |
| P2-5 | **Bounded delivery**, backpressure and fairness between runs |
| P2-6 | **Independent workers** in milestone 2B. Heartbeats are information. Only leases decide about recovery. |
| P2-7 | **A logical step has a stable identifier**, the run ID and the node ID, which is the same for all attempts. Connectors may also need a business key that stays the same across linked recovery runs. **Idempotency inside FlowForge doesn't mean that outside effects happen exactly once.** |
| P2-8 | **Metrics in the Prometheus format**, without requiring a complete monitoring system in Phase 2 |
| P2-9 | **The limit of one run is accepted for now**: about 46 steps per second. Consistency is never weakened for a better benchmark. Measured again in milestone 2D. |

Phase 2 has five milestones, 2A to 2E, each with its own pull request and report: see the [roadmap](../ROADMAP.md).

## Decisions of milestone 2A

- **While Redis is away, ready steps wait.** Nothing falls back to PostgreSQL. Steps in progress continue, results are saved,
  new runs are accepted. This changes what Phase 1 did, where Redis wasn't needed.
- **A message has four fields**: version, run, node and the number of the next attempt. A separate generation of the
  dispatch isn't needed, because the attempt number changes whenever a step becomes ready again.
- **The dispatcher never creates the stream while sending** (`XADD NOMKSTREAM`). A missing stream is proof that everything
  sent is lost, so all ready steps are marked as not sent *before* the stream is created again.
- **The backlog is counted in PostgreSQL**, not by the length of the stream. Invalid or old messages can therefore never stop
  the delivery.
- **No command to Redis is repeated by the client.** Every command has one limit for everything: connecting, sending and waiting.
- **Execution doesn't wait for the acknowledgement**, because a frozen Redis would use up the lease.

Details: [Redis delivery](../architecture/redis-delivery.md).

## Alternatives

| Instead of | Why not |
| --- | --- |
| Falling back to claims from PostgreSQL during an outage | Runs would continue without Redis. But it is a second way of dispatching, against P2-2, used only in emergencies and so rarely tested. With several workers all of them would start searching PostgreSQL at the same moment. It can be added later without changing the contract. |
| Acknowledging after the result | Two timers for one step. A long step would be delivered again while its lease is valid. |
| A transactional outbox | Rows would be marked as sent when Redis loses them: see 0003 |
| `IDMP`, the protection of `XADD` against duplicates | Covers one of several causes. Duplicates are harmless here. |
| Limiting the stream with `MAXLEN` | Removes the oldest messages, which are the ones that waited longest. Age is the better criterion, as an old message was sent again. |

## Consequences

- Redis is needed for progress, though never for safety. The engine isn't healthy without it.
- Each step takes one more hop. Chains get 5 to 10 % slower, parallel steps a third faster. Several engines on one large run get slower than one,
  which milestone 2B has to solve: see the [benchmark](../benchmarks/phase-2a.md).
- A step can be sent several times if workers are busy for longer than `ENGINE_RECONCILE_SECONDS`. That costs a refused
  claim, not an execution.
- Redis 8.8 or newer is required, because of `XNACK`.
