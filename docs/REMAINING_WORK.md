# Remaining work

What is required and not verified yet. A line is removed only when its evidence is in [the progress](MASTER_PROGRESS.md). Optional ideas are in [another list](POST_IMPLEMENTATION.md).

| | Requirement | Source | Status |
| --- | --- | --- | --- |
| 2D.3 | Design for a locked run (O-6) is written, and is built only if the owner agrees | [Proposal 0015](decisions/0015-locked-runs.md) | BLOCKED |
| 2D.5 | Endurance of 8 hours. 30 minutes and 2 hours have passed. | [Results](benchmarks/phase-2d5.md#endurance) | IN PROGRESS |
| 4 | Real services with real credentials | [Connectors](architecture/connectors.md) | BLOCKED: needs accounts |
| 5 | Deleting old data | [Proposal 0018](decisions/0018-retention.md) | BLOCKED |
| 5 | A newer Caddy without known vulnerabilities | [F-16](TECHNICAL_DEBT.md#f-16-known-vulnerabilities-in-the-container-images) | BLOCKED: waits for a release |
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
