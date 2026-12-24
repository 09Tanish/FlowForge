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

## Implemented: from a draft to a pending run

1. The API saves a [draft](workflow-persistence.md), and publishes it as a [version](workflow-versioning.md) if it
   is [valid](graph-validation.md).
2. A request with a key creates one run of that version, with all of its steps
   [in one transaction](transaction-boundaries.md). Everything is pending.

## Implemented: executing the run

1. The active [orchestrator](execution-engine.md) finds the pending run and starts it. Its first steps become ready.
2. The dispatcher sends a hint about each ready step through [Redis](redis-delivery.md).
3. One of the [workers](distributed-workers.md) receives it, [claims](task-claiming.md) the step in PostgreSQL, loads what the steps before it sent, and
   [executes](node-execution.md) the node without an open transaction.
4. It saves the outputs, the end of the attempt and the [next steps](execution-planning.md) in one transaction, and signals the
   dispatcher. This repeats until the run has [ended](state-machines.md).
5. The web interface reads runs, steps and events from the API. It asks again every few seconds while a run is in
   progress.

Every change of state is committed to PostgreSQL before anything acts on it.
