# 0014: Scheduling of workflows

- **Status:** Accepted by the owner on 2026-12-30, built.
- **Belongs to:** Phase 2E. Carries out D-2 of the [implementation decisions](../IMPLEMENTATION_DECISIONS.md).
- **Details:** [scheduling](../architecture/scheduling.md), [API](../api/schedules.md).

## Context

Workflows run only when somebody asks. They should also run at set times. A scheduler must not create two runs for one
time, not even after a crash or with several of them, and PostgreSQL stays the only source of truth.

## Decision

1. **A process of its own**, `services/scheduler`, in the Compose profile `scheduling`. The usual start stays as it was.
2. **One transaction for each occurrence**: a due schedule locked with `SKIP LOCKED`, its occurrence, its run and the
   next time. The occurrence is unique in PostgreSQL. No Redis and no leadership.
3. **A schedule pins a version.** A newer one is only shown.
4. **An own cron parser** in the core, so that the rules for time zones are ours and testable, without a dependency.
5. **Missed times:** `skip` or `latest`, never all of them.
6. **Overlap:** `allow` or `skip`.
7. **Deleting hides** a schedule. Its history stays.

## Consequences

- **Better:** at most one run for each time, by the database and not by timing.
- **Worse:** one more process to run, and one more connection to PostgreSQL. A scheduler that isn't started means
  that nothing happens, which only `overdue` says.
- Two tables that grow by one row for each occurrence. [Deleted after 90 days](../architecture/retention.md), if that is switched on.
- The scheduler and the API need the same `API_RETRIES_ENABLED`.
- The scheduler has no metrics yet.

## Not chosen

- **The orchestrator creates the runs.** Less to operate, but two jobs in one process, against the
  [planned separation](../architecture/service-responsibilities.md).
- **A leader among the schedulers.** Not needed, because each occurrence is locked and unique.
- **A library for cron.** A dependency for about a hundred lines, with other rules for the gap in spring.
