# Data flow

## Implemented: a status check

1. The browser requests `/api/v1/health` and `/api/v1/ready` on load and every 15 seconds.
2. The API gives the request an ID, or keeps a safe one from `X-Request-ID`.
3. For readiness it checks PostgreSQL (`SELECT 1`) and Redis (`PING`) at the same time, each limited by
   `DEPENDENCY_TIMEOUT_SECONDS`.
4. It answers 200, or 503 with the state of each dependency.
5. It writes one JSON log line with the request ID, path, status and duration.

A failed request, except a 503 from readiness, has this shape:

```json
{ "error": { "code": "not_found", "message": "Not Found", "request_id": "…" } }
```

## Planned: the life of a workflow run

Nothing in this diagram is implemented. Phase 1 fixes the exact states.

```mermaid
stateDiagram-v2
  [*] --> Pending: run created from a published version
  Pending --> Running: orchestrator claims it
  Running --> Running: step finished, more to do
  Running --> Waiting: retry delay
  Waiting --> Running: delay is over
  Running --> Succeeded: all steps done
  Running --> Failed: a step has no attempts left
  Pending --> Cancelled
  Running --> Cancelled
  Waiting --> Cancelled
  Succeeded --> [*]
  Failed --> [*]
  Cancelled --> [*]
```

Every change of state is committed to PostgreSQL before anything acts on it.
