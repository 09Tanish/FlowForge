# 0005: One engine process in Phase 1

Status: accepted by the owner on 2026-12-22.

## Context

The orchestrator and the worker have separate jobs. Running them as separate processes from the start
adds operation and testing before the engine itself works.

## Decision

- Phase 1 runs one engine process, separate from the API.
- Inside it, the orchestrator and the worker are separate modules. They exchange state only through
  PostgreSQL and never call each other.
- Phase 2 splits them into processes, and workers then scale on their own.

## Consequences

- An API restart doesn't interrupt a run.
- The later split is mostly a change of deployment.
- One blocked step can delay the others, so Phase 1 only has trusted, built-in step types. Steps that run
  user code need isolated workers.
- Safe logging of background errors (F-15) must be in place first.
