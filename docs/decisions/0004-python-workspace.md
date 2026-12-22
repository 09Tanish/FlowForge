# 0004: One Python workspace with a pure core package

Status: accepted by the owner on 2026-12-22. Implemented in Phase 1.

## Context

The engine needs the API's settings, logging and database code, but Docker builds see only `apps/api`. The
workflow rules will also be used without a database, for example by simulation and by checks of imported or
generated workflows.

## Decision

- A uv workspace at the root of the repository, with one lockfile. Docker builds use the root as context.
- `packages/core`: definitions, graph validation and state rules. It has no input or output, and doesn't
  depend on FastAPI, SQLAlchemy or Redis. Time and new IDs are passed in.
- `packages/shared`: settings, logging and database code.
- `apps/api` and the engine depend on both. The packages never depend on an application.

## Consequences

- The boundary is enforced by dependencies, not only by agreement.
- Dockerfiles, CI and the development guides change once.
- A change to a package rebuilds every image that uses it.
