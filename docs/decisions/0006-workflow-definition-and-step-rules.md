# 0006: Workflow format and step rules

Status: accepted by the owner on 2026-12-22, with the clarification on attempts below.

## Context

Published workflows are kept for good and every later part depends on their format. Editing, simulation,
generated workflows, replay and exchange with n8n should not need a new one.

## Decision

- The format is the one in [workflow definition](../architecture/workflow-definition.md). The format, each
  workflow and each node type have separate [versions](../architecture/workflow-versioning.md).
- IDs are separate from names, also for connections. Connections use named ports.
- Unknown fields are refused. `metadata` is the only place for foreign or visual data.
- Node types are described by [contracts](../architecture/node-contracts.md). An input accepts one connection
  unless its contract allows more, so branches meet in a merge node.
- A graph can't contain loops. **A step has one accepted outcome in each run**, however many connections lead
  to it.
- **It can take several attempts to get there.** If a worker disappears, the step is started again with the
  next attempt number. A repeated result, or one from an earlier attempt, never replaces the accepted one.
- **Effects outside FlowForge can happen more than once.** A worker can disappear after calling a service and
  before reporting it. Such steps need an idempotency key, or a check of what already happened. FlowForge
  doesn't promise exactly-once execution.
- A step waits for everything before it. It runs if every required input has an active connection, and is
  [skipped](../architecture/failure-semantics.md) otherwise.
- A failed step fails the run. Steps that are running may finish. Cancelling ends everything at once.
- Decisions are pure functions of the plan, the saved state and an event. The state records which output
  ports were used, not the data.

## Alternatives

- **Ignoring unknown fields** would hide typing errors and lose data without a sign.
- **Running a step once for each incoming connection**, as n8n does in some cases, makes the number of steps
  unpredictable and joins ambiguous.
- **Loops in the graph** would need several runs of one step, limits and another history. Repetition can later
  become a node that starts another workflow.
- **Letting independent branches continue after a failure** would finish more work, but a run that has
  already failed would go on causing effects.
- **Waiting for running steps when a run is cancelled** would need another state, and a slow step could
  delay it for a long time.

## Consequences

- Changing any field of the format needs a new `schema_version`.
- n8n workflows with loops, or that rely on a node running several times, can't be converted directly. The
  import has to detect them.
- A node type can't have ports that depend on its settings. That would be a new version of the contract.
- A cancelled step may already have had effects outside FlowForge.
- "Continue after an error" doesn't exist yet. It can be added as another output port.
