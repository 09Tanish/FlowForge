# Service responsibilities

| Part | State | Does | Does not |
| --- | --- | --- | --- |
| Web | Implemented, read only | Shows workflows and runs with data from the API | Reach PostgreSQL or Redis |
| API | Implemented | Validates requests, manages workflows, publishes versions, accepts, shows and cancels runs | Execute steps or decide what runs next |
| Migration job | Implemented | Upgrades the schema once, before the API starts | Run alongside requests |
| Orchestrator | Implemented, in the [engine](execution-engine.md) | Starts runs, and gives up attempts of an engine that disappeared | Execute steps |
| Dispatcher | Implemented, in the engine | Sends ready steps to Redis, and sends them again if nobody claims them | Decide which steps are ready |
| Worker | Implemented, in the engine | Receives messages, claims the steps in PostgreSQL, executes them and records the results | Contain rules about what follows. The core decides that. |
| Scheduler | Planned, milestone 2E | Creates runs at their scheduled time | Execute or order steps |

## Communication

Orchestrator, dispatcher and worker still run in one process
([0005](../decisions/0005-one-engine-process-in-phase-1.md)). They become separate processes in milestone 2B.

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
  O->>P: Find ready steps that weren't sent
```

Services never call each other directly. They share state through PostgreSQL and are told about work
through Redis. A step is saved in PostgreSQL before it is sent, so one that was saved but never sent
can be found and sent again. See
[0003](../decisions/0003-step-row-records-dispatch.md) and [Redis delivery](redis-delivery.md).
