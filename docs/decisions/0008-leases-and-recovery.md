# 0008: How the engine reserves, recovers and fails steps

Status: accepted by the owner on 2026-12-23, subject to the
[final audit of Phase 1](../reviews/phase-1-final-audit.md), which confirmed it.

## Context

[0002](0002-postgres-hands-out-work-in-phase-1.md) lets PostgreSQL hand out work with leases. What happens to a
lost attempt, and what counts as a failure, is visible to everyone who builds workflows or reads error codes.

## Decision

- Leases belong to attempts, use the clock of PostgreSQL, and are renewed every third of their duration.
- The **attempt number** decides whether a result counts, not the time. A result that arrives after its lease still
  counts if nobody has given the attempt up.
- A lost attempt is repeated, three starts at most. Node types with outside effects say so, and **aren't repeated**: they
  fail with `outcome_unknown`.
- A failed step isn't repeated. Retries are Phase 2.
- Conditions and mappings **fail** on missing fields and wrong types, instead of choosing a path or `null`.
- Failures have stable codes and messages without data. Details go to the log, under a reference.
- The engine keeps states in memory, but compares the number of the last event under the lock before using them.
- The API cancels by itself. The interface is read only in this phase.

## Alternatives

- **Taking over the leases of the last engine at once** after a restart would save up to 30 seconds. But nothing
  proves that the old process is gone, and a step could be executed twice at the same time.
- **Refusing every result after its lease** is simpler to explain, but repeats work that is already done.
- **`false` for a missing field** is convenient, and hides mistakes in the data.
- **Holding the transaction open during the execution** needs no leases, but blocks connections and locks for as long
  as a node works.

## Consequences

- After a crash, the interrupted steps wait for up to one lease. Other steps continue at once.
- Whoever adds a node type must decide honestly whether it can be repeated.
- The codes and the behaviour of the built-in nodes, version 1, can't change any more once workflows rely on them.
