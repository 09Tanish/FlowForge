# Service responsibilities

| Part | State | Does | Does not |
| --- | --- | --- | --- |
| Web | Implemented, read only | Shows workflows and runs with data from the API | Reach PostgreSQL or Redis |
| API | Implemented | Validates requests, manages workflows, publishes versions, accepts, shows and cancels runs | Execute steps or decide what runs next |
| Migration job | Implemented | Upgrades the schema once, before the API starts | Run alongside requests |
| Orchestrator | Implemented, in the [engine](execution-engine.md) | Starts runs, and gives up attempts of an engine that disappeared. From Phase 2 it also sends steps to Redis. | Execute steps |
| Worker | Implemented, in the engine | Claims steps, executes them and records the results | Contain rules about what follows. The core decides that. |
| Scheduler | Planned, Phase 2 | Creates runs at their scheduled time | Execute or order steps |

## Planned communication

The diagram shows Phase 2. In Phase 1 the worker claims steps from
PostgreSQL without Redis ([0002](../decisions/0002-postgres-hands-out-work-in-phase-1.md)), and runs in one
process with the orchestrator ([0005](../decisions/0005-one-engine-process-in-phase-1.md)).

```mermaid
sequenceDiagram
  participant A as API
  participant P as PostgreSQL
  participant O as Orchestrator
  participant R as Redis Streams
  participant W as Worker
  A->>P: Save run (pending)
  O->>P: Claim run, save ready steps
  O->>R: Send step reference
  R->>W: Deliver (at least once)
  W->>P: Claim attempt by unique key
  W->>W: Execute step
  W->>P: Commit result
  W->>R: Acknowledge
  O->>P: Read result, decide next steps
```

Services never call each other directly. They share state through PostgreSQL and are told about work
through Redis. A step is saved in PostgreSQL before it is sent, so one that was saved but never sent
can be found and sent again. See
[0003](../decisions/0003-step-row-records-dispatch.md).
