# Worker

**Not implemented.** The first worker is planned for Phase 1, and scaling to many in Phase 2.

Takes one task at a time from Redis Streams, runs it, and records the result in PostgreSQL. See
[service responsibilities](../../docs/architecture/service-responsibilities.md).
