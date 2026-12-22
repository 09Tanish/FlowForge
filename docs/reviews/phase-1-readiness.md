# Phase 1 readiness

Commit reviewed: `09c7410d1492db26e00d47a1e33afd8855353251`

## Verdict

The foundation suits the workflow engine, and nothing found would force a major rewrite. Phase 1 can
begin after the defects marked as blocking in the [register](phase-0-defect-register.md) are fixed and the
four decisions below are made.

## Decisions needed from the owner

| # | Question | Why now | Recommendation |
| --- | --- | --- | --- |
| 1 | Does Phase 1 use Redis Streams? | The documents disagree. ADR 0001 says implementation starts in Phase 1, the roadmap puts distribution in Phase 2. | Phase 1: one worker that claims steps from PostgreSQL. Phase 2: Redis delivery. |
| 2 | How does a saved step reach Redis reliably? | `service-responsibilities.md` leaves it open. It affects the tables. | A transactional outbox. Decide now, build in Phase 2. |
| 3 | Where does shared code live? | Docker builds only see `apps/api`, so a worker can't use the API's settings, logging or database code. | A uv workspace at the root, with the root as build context. |
| 4 | Is one orchestrator plus one worker process needed in Phase 1? | The roadmap doesn't say. | One engine process with separate modules. Split it in Phase 2. |

## Capabilities

| Capability | Exists | Missing | Risk | Recommended decision | Phase |
| --- | --- | --- | --- | --- | --- |
| A. Definition schema | Pydantic, JSONB available | The schema | High: hard to change once stored | Include a `schema_version` in every document | 1 |
| B. Node and edge contracts | Nothing | Node types, input and output rules | High: every integration depends on it | Stable string IDs, typed node settings, edges with named ports | 1 |
| C. DAG validation | Nothing | Pure validation module | Low | No I/O, returns all errors at once | 1 |
| D. Cycle detection | Nothing | Part of C | Low | `graphlib` from the standard library names the cycle | 1 |
| E. Topological order | Nothing | Part of C | Low | `graphlib`, with ties broken by node ID | 1 |
| F. Dependency resolution | Nothing | Rule for "ready" nodes | Medium: branches and skipped nodes | Define how a skip spreads before writing code | 1 |
| G. Versioning | Naming rules for constraints | Tables | Medium | Unique `(workflow_id, version)`, drafts kept apart | 1 |
| H. Immutable snapshots | ADR 0001 | Enforcement | Medium | Runs reference a version. A database trigger refuses changes to it. | 1 |
| I. Run states | Draft diagram | Transition table | High | One pure transition function, updates conditional on the old state | 1 |
| J. Node states | Nothing | States and attempts | High | Attempts in their own table, unique `(node_run_id, number)` | 1 |
| K. History | JSON logs only | Events table | Medium: grows fast | Append only, written in the same transaction as the state | 1 |
| L. Basic worker | Settings, engine factory | Process, session handling | Medium: F-04 | Claim with `FOR UPDATE SKIP LOCKED` and a lease | 1 |
| M. Determinism | Nothing | Clock and ID injection | Medium | The engine receives the time and IDs, never reads them | 1 |
| N. Failure propagation | Nothing | Policy | Medium | Phase 1: a failed node fails the run. Retries in 2. | 1, 2 |
| O. API contracts | `/api/v1`, one error shape, OpenAPI | Resources, paging, idempotency of "start run" | Medium | Cursor paging, `Idempotency-Key` on run creation | 1 |

Later capabilities:

| Capability | Supported by the foundation? | Note |
| --- | --- | --- |
| Redis Streams, independent workers, crash recovery | Yes | Needs leases or attempt numbers, so that a slow worker can't overwrite a newer attempt |
| Scheduling | Yes | PostgreSQL can hold due times |
| Horizontal scaling | Yes | The API has no local state. Plan the PostgreSQL connection limit: each process may open 15. |
| Live updates | Yes, with a change | Browser calls go straight to the API, so a WebSocket needs its own sign-in design |
| React Flow editor | Yes, with a change | The page container is capped at 1152 px. The editor route needs a full-width layout. |

## Database readiness

Tested with temporary migrations outside the repository: tables with JSONB, foreign keys and unique
constraints were created, named by the convention, repeated without effect and removed again. A failing
migration rolled back completely.

Before the first tables:

- Add an advisory lock (F-09) and make failures log cleanly (F-02).
- Add a session factory and decide where a transaction begins and ends.
- Import models in one place. If a model module isn't imported, `alembic check` passes without seeing it.
- All pending migrations share one transaction, so the failure of one undoes the others. That is a good
  default. Record it.

## Recommended order for Phase 1

1. Record the four decisions.
2. Set up the workspace and shared build context, and move settings, logging and database code.
3. Definition schema and graph validation, as pure code.
4. State transitions for runs and nodes, as pure code.
5. Tables: workflows, versions, runs, node runs, attempts, events.
6. Session handling and storage.
7. API for definitions, publishing and runs.
8. The engine loop with one worker and two or three built-in node types.
9. Crash and restart tests, then a read-only view in the interface.

**First task:** step 3, once steps 1 and 2 are done. It needs no database, every later part depends on it,
and mistakes in it are the most expensive to correct.
