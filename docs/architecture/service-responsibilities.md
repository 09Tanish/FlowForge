# Service responsibilities

| Part | State | Does | Does not |
| --- | --- | --- | --- |
| Web | Implemented, read only | Shows workflows and runs with data from the API | Reach PostgreSQL or Redis |
| API | Implemented | Validates requests, manages workflows, publishes versions, accepts, shows and cancels runs | Execute steps or decide what runs next |
| Migration job | Implemented | Upgrades the schema once, before the API starts | Run alongside requests |
| Orchestrator | Implemented, a process. [One is active.](dispatcher-ownership.md) | Starts runs, wakes steps whose retry is due, ends runs at their deadline, gives up attempts of workers that disappeared, marks silent workers | Execute steps |
| Dispatcher | Implemented, in the orchestrator's process | Sends ready steps to Redis, and sends them again if nobody claims them. Limits the backlog and shares it fairly. | Decide which steps are ready |
| Worker | Implemented, [any number of processes](distributed-workers.md) | Receives messages, claims the steps in PostgreSQL, executes them, records the results and reports how it is doing | Contain rules about what follows. The core decides that. |
| Scheduler | Implemented, optional, not yet accepted. [Any number of processes](scheduling.md). | Creates runs at their scheduled time, directly in PostgreSQL. Pauses schedules of archived workflows. [Deletes old data](retention.md), if that is switched on. | Execute or order steps, or use Redis |

## Communication

```mermaid
sequenceDiagram
  participant A as API
  participant P as PostgreSQL
  participant O as Orchestrator and dispatcher
  participant R as Redis Streams
  participant W as Worker
  A->>P: Save run (pending)
  O->>P: Start run, save ready steps
  O->>R: Send step reference
  R->>W: Deliver (at least once)
  W->>P: Claim this attempt, with a lease
  W->>R: Acknowledge
  W->>W: Execute step
  W->>P: Commit result and the next ready steps
  W-->>R: Signal, "look now"
  R-->>O: Wake up
  O->>P: Find ready steps that weren't sent
```

Services never call each other directly. They share state through PostgreSQL and are told about work
through Redis. A step is saved in PostgreSQL before it is sent, so one that was saved but never sent
can be found and sent again. See
[0003](../decisions/0003-step-row-records-dispatch.md), [Redis delivery](redis-delivery.md) and
[distributed workers](distributed-workers.md).
