# 0001: PostgreSQL holds the truth, Redis Streams delivers

Status: accepted for the design. Implementation starts in Phase 1.

## Context

Runs must survive crashes of any process, and workers must scale independently. Two stores that both
hold run state would drift apart.

## Decision

- PostgreSQL holds definitions, runs, steps and results. Redis holds only references to work.
- A published workflow version is immutable, and each run points to one.
- Delivery is at least once. Workers commit a result before acknowledging its task.
- Each step attempt has a unique key in PostgreSQL, which makes repeated delivery harmless there.

## Consequences

- Redis can be emptied. Unfinished work is sent again from PostgreSQL.
- Every step costs database writes, so PostgreSQL limits throughput first.
- A crash between saving a step and sending it leaves it unsent, so a recovery sweep is required.
- Effects on external services can happen twice unless the service accepts an idempotency key.
