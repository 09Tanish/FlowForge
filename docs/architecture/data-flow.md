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

## Planned: executing the run

The rules exist in `packages/core` and the [storage](run-persistence.md) in `packages/shared`. The engine
that uses them follows in Phase 1C.2.

1. The engine starts the run. Its first steps become ready.
2. A worker claims a ready step, executes it, and reports the result.
3. The orchestrator asks [the core](execution-planning.md) what follows, and saves it in the same
   transaction. This repeats until the run has [ended](state-machines.md).

Every change of state is committed to PostgreSQL before anything acts on it.
