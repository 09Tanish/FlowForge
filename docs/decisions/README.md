# Decision records

One numbered file for each decision that is costly to reverse: context, decision, consequences. Don't
rewrite an accepted record. Add a new one that replaces it.

- [0001: PostgreSQL holds the truth, Redis Streams delivers](0001-postgres-truth-redis-delivery.md)
- [0002: PostgreSQL hands out work in Phase 1, Redis Streams from Phase 2](0002-postgres-hands-out-work-in-phase-1.md)
- [0003: The step's own row records whether it was sent](0003-step-row-records-dispatch.md)
- [0004: One Python workspace with a pure core package](0004-python-workspace.md)
- [0005: One engine process in Phase 1](0005-one-engine-process-in-phase-1.md)
- [0006: Workflow format and step rules](0006-workflow-definition-and-step-rules.md)
- [0007: How workflows and runs are saved](0007-persistence.md)
- [0008: How the engine reserves, recovers and fails steps](0008-leases-and-recovery.md)
- [0009: How Redis delivers steps, and the rules for Phase 2](0009-redis-delivery.md)
- [0010: One active orchestrator, many workers, and how they stay quick](0010-distributed-workers.md)
- [0011: Retries, lost attempts and failures for good](0011-retries-and-terminal-failures.md)
- [0012: Fairness between new runs and very many due retries](0012-fairness-after-an-outage.md)
- [0013: Seeing what happens, measuring it, and proving that it lasts](0013-observability-and-reliability.md)
- [0014: Scheduling of workflows](0014-scheduling.md) (proposed, built, waits for the owner)
- [0015: Going on beside a run that stays locked](0015-locked-runs.md) (proposed)
- [0016: Connectors, credentials and webhooks](0016-connectors.md) (proposed, built, waits for the owner)
- [0017: Sign-in, roles and audit log](0017-sign-in-and-roles.md) (proposed, built, waits for the owner)
- [0018: Retention, sensitive data and credentials](0018-retention.md) (proposed, not built, waits for the owner)
