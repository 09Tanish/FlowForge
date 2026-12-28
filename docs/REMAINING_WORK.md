# Remaining work

What is required and not verified yet. A line is removed only when its evidence is in [the progress](MASTER_PROGRESS.md). Optional ideas are in [another list](POST_IMPLEMENTATION.md).

| | Requirement | Source | Status |
| --- | --- | --- | --- |
| 2D.3 | Design for a locked run (O-6) is written, and is built only if the owner agrees | [Proposal 0015](decisions/0015-locked-runs.md) | BLOCKED |
| 2D.4 | R4, R5 and R14 with 10 minutes | [Commands](benchmarks/phase-2d4.md#results) | PENDING |
| 2D.5 | Endurance of 30 minutes, 2 hours and 8 hours | [Criteria](architecture/reliability-testing.md) | PENDING |
| 4 | Real services with real credentials | [Connectors](architecture/connectors.md) | BLOCKED: needs accounts |
| 5 | Deleting old data | [Proposal 0018](decisions/0018-retention.md) | BLOCKED |
| 5 | Correction for `busybox` in three images | [F-16](TECHNICAL_DEBT.md#f-16-known-vulnerabilities-in-the-container-images) | PENDING |
| All | The new CI jobs on GitHub | `ci.yml` | BLOCKED: no quota |

## For the owner

| Decision | Needed for |
| --- | --- |
| [Policy for retention, sensitive data and credentials](decisions/0018-retention.md) | Use by several people |
| [Locked runs](decisions/0015-locked-runs.md): may the design be tried? | The goal of 1 second beside a locked run, and F-25 |
| [Schedules](decisions/0014-scheduling.md), [connectors](decisions/0016-connectors.md), [sign-in and roles](decisions/0017-sign-in-and-roles.md), and the [provisional choices](IMPLEMENTATION_DECISIONS.md) | Their acceptance |
| [Acceptance of 2D](acceptance/phase-2d-acceptance.md) | The end of 2D |
| Opening `API_RETRIES_ENABLED` | Retries and recovery in normal use |
| Push and CI again | Pull requests |
| Using the backup script once yourself | One of the [conditions](architecture/backup-restoration.md#before-api_retries_enabled-may-be-opened) for opening the switch |
