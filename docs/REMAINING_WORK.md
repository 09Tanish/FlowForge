# Remaining work

What is required and not verified yet. A line is removed only when its evidence is in [the progress](MASTER_PROGRESS.md). Optional ideas are in [another list](POST_IMPLEMENTATION.md).

| | Requirement | Source | Status |
| --- | --- | --- | --- |
| 2D.3 | At most 1 second beside a locked run (O-6) | [Decision 0015](decisions/0015-locked-runs.md) | NOT MET. [Tried and refused](benchmarks/phase-2d-locked-runs.md) on 2026-12-30: a documented limitation |
| 4 | Real services with real credentials | [Connectors](architecture/connectors.md) | BLOCKED: needs accounts |
| 5 | A newer Caddy without known vulnerabilities | [F-16](TECHNICAL_DEBT.md#f-16-known-vulnerabilities-in-the-container-images) | BLOCKED: waits for a release |
| 2D.4 | The workflow for scenarios and endurance on GitHub, started by hand | `reliability.yml` | NOT RUN there. It uses much of the quota. |

## For the owner

| Decision | Needed for |
| --- | --- |
| Opening `API_RETRIES_ENABLED` | Retries and recovery in normal use |
| Using the backup script once yourself | One of the [conditions](architecture/backup-restoration.md#before-api_retries_enabled-may-be-opened) for opening the switch |
