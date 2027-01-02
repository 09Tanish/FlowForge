# Acceptance of 2E and Phases 3 to 5

**Accepted by the owner on 2026-12-30**, with "Accept and merge PR 19". [PR 19](https://github.com/09Tanish/FlowForge/pull/19) is merged as `80250d3`. All eight CI jobs had passed on its last commit, `8570485`.

## What is accepted

- 2E scheduling, 3 visual builder, 4 integrations, 5 security, retention and the files for production: [progress with evidence](../MASTER_PROGRESS.md).
- Decisions [0014](../decisions/0014-scheduling.md), [0016](../decisions/0016-connectors.md) and [0017](../decisions/0017-sign-in-and-roles.md), and the choices for [0018](../decisions/0018-retention.md#chosen-while-building-it).
- The choices [D-1 to D-6](../IMPLEMENTATION_DECISIONS.md).

## What this doesn't change

- **`API_RETRIES_ENABLED` stays `false`.** Opening it has [its own conditions](../architecture/backup-restoration.md#before-api_retries_enabled-may-be-opened).
- Nothing is deployed.
- Not tested: connectors with real services, a real server, Firefox, Safari and screen readers, more than one machine, and `reliability.yml` on GitHub.
- The [open findings](../TECHNICAL_DEBT.md) F-14, F-16 and F-25 stay open, and so does the limitation [beside a locked run](../benchmarks/phase-2d-locked-runs.md).
- The [checklist for trying it yourself](final-checklist.md) wasn't reported as done.
