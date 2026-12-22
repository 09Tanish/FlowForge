# Worker

**Not implemented.** The first worker is planned for Phase 1, and scaling to many in Phase 2.

Claims a step, runs it, and records the result in PostgreSQL. Steps come from PostgreSQL in Phase 1 and
through Redis Streams from Phase 2. See
[service responsibilities](../../docs/architecture/service-responsibilities.md).
