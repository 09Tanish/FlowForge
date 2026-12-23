# 0007: How workflows and runs are saved

Status: accepted by the owner on 2026-12-22, with this clarification:

> Published versions must remain immutable during normal application operations. Permanent retention is acceptable
> for local development. Before multi-user deployment, introduce an approved retention, sensitive-data removal and
> credential-management policy.

The requirement is recorded in [technical debt](../TECHNICAL_DEBT.md#needed-at-a-fixed-point).

## Context

Published versions and the history of runs are kept for good, and clients depend on the behaviour of the API.
Both are costly to change later.

## Decision

- Seven tables: workflows with their draft, versions, runs, steps, attempts, outputs and events. Each fact
  has one home: see [database schema](../architecture/database-schema.md).
- Definitions, inputs and outputs are stored as `json` in the canonical text of the core.
- A trigger refuses every change of a published version.
- Every change of a workflow needs its current revision in `If-Match`.
- Every new run needs an `Idempotency-Key`. It is kept as long as the run, and belongs to one workflow.
- The state of steps is in rows, and PostgreSQL holds no rule about them. `packages/core` decides, and
  `packages/shared` saves the difference. The API and the engine use the same code.
- Events are history. The state isn't calculated from them.

## Alternatives

- **`jsonb`** can be searched, but rewrites numbers and the order of keys. A version would no longer be what
  was published.
- **The state of a run as one document** is simple, but every step would rewrite the state of all steps, and
  workers couldn't claim single steps.
- **Calculating the state from events** would need all of them for each decision, or snapshots, which are a
  second source of truth.
- **A separate table for drafts** would always have exactly one row for each workflow.
- **Outputs in the row of the step or attempt** would make every decision and every update carry the data, or
  need a second list of the used ports.
- **Optional `If-Match` and `Idempotency-Key`** are more convenient, but whoever forgets them loses changes or
  starts runs twice without noticing.
- **Rules about states as triggers** would be a second state machine.

## Consequences

- `flowforge-shared` depends on `flowforge-core`. The core still depends on nothing of FlowForge.
- Looking for workflows by the contents of their nodes needs an additional index or table later.
- Versions can't be deleted, not even to remove a secret that someone published by mistake. An administrator
  would have to disable the trigger. This needs a rule before several people use FlowForge.
- Runs grow without limit until there is a retention rule.
