# 0006: Workflow format and step rules

Status: proposed. Accepted when the owner merges the pull request that adds it.

## Context

Published workflows are kept for good and every later part depends on their format. Editing, simulation,
generated workflows, replay and exchange with n8n should not need a new one.

## Decision

- The format is the one in [workflow definition](../architecture/workflow-definition.md). It carries its own
  version, and every node carries the version of its type.
- IDs are separate from names. Connections use named ports.
- Unknown fields are refused. `metadata` is the only place for foreign or visual data.
- A graph can't contain loops.
- A node waits for everything before it, and runs if at least one connection was taken.
- A failed node fails the run. Steps that are running may finish.
- `decide()` works out what follows from the saved steps alone. It keeps no state, so calling it again after a
  crash gives the same answer.

## Alternatives

- **Ignoring unknown fields** would hide typing errors and lose data without a sign.
- **Running a node once for each incoming connection**, as n8n does in some cases, makes the number of steps
  unpredictable and joining branches ambiguous.
- **Loops in the graph** would need several runs of one step, limits and another history. Repetition can later
  become a node that starts another workflow.

## Consequences

- n8n workflows with loops can't be imported. The import has to say so.
- n8n workflows that rely on a node running several times behave differently, so the import has to detect them.
- A node type can't have ports that depend on its settings. That would be a new version of the contract.
- "Continue after an error" doesn't exist yet. It can be added as another output port.
