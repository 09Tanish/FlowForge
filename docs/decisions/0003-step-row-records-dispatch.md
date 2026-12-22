# 0003: The step's own row records whether it was sent

Status: accepted by the owner on 2026-12-22. The columns come in Phase 1 with the step tables, sending in
Phase 2.

## Context

A crash between saving a step and sending it to Redis would lose the step. 0001 also allows Redis to be
emptied at any time, which loses tasks that were already sent.

## Decision

- The step's row in PostgreSQL records when it was last sent.
- A sweep sends ready steps that were never sent, and steps sent long ago that nobody claimed.
- There is no separate outbox table for steps. Writing to PostgreSQL and Redis without this record isn't
  allowed.

## Alternatives

A transactional outbox covers a crash before sending, but not an emptied Redis: its rows would already be
marked as sent. It would need the same sweep as well.

## Consequences

- One mechanism covers both ways to lose a task.
- The sweep needs an index on ready steps, and an interval that is long enough to avoid needless repeats.
- A step can be sent twice. Claiming by attempt number makes that harmless inside FlowForge.
- An outbox may still be added later for other events, such as webhooks or live updates.
