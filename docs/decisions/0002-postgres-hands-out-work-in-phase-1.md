# 0002: PostgreSQL hands out work in Phase 1, Redis Streams from Phase 2

Status: accepted by the owner on 2026-12-22. Narrows the timing in
[0001](0001-postgres-truth-redis-delivery.md), which said that Redis delivery starts in Phase 1.

## Context

The engine needs a way to give steps to a worker. Building the engine and Redis delivery together would
make it hard to tell engine errors from delivery errors.

## Decision

- In Phase 1 a worker claims ready steps from PostgreSQL with `FOR UPDATE SKIP LOCKED` and a lease that
  expires.
- Every attempt has a number. A result is accepted only from the current attempt.
- Redis Streams takes over delivery in Phase 2. PostgreSQL stays the only source of truth.

## Consequences

- Crash tests in Phase 1 involve one system only.
- Polling adds a short delay before a step starts, and limits throughput until Phase 2.
- The claim by attempt number stays in Phase 2, because Redis can deliver a task twice.
- Redis retries (F-17) must be settled before Phase 2 starts to send work.
