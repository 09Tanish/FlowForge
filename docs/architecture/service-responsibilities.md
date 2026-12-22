# Service responsibilities

| Part | State | Does | Does not |
| --- | --- | --- | --- |
| Web | Implemented (shell) | Shows the interface and calls the API | Reach PostgreSQL or Redis |
| API | Implemented (health only) | Validates requests, and later manages definitions and accepts runs | Execute steps or decide what runs next |
| Migration job | Implemented | Upgrades the schema once, before the API starts | Run alongside requests |
| Orchestrator | Planned, Phase 1 | Decides the next steps of a run, records them, sends them out | Execute steps |
| Worker | Planned, Phases 1 and 2 | Executes one step and records the result | Decide what runs next |
| Scheduler | Planned, Phase 2 | Creates runs at their scheduled time | Execute or order steps |

## Planned communication

Nothing in this diagram is implemented.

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
can be found and sent again. Phase 1 decides the exact mechanism.
