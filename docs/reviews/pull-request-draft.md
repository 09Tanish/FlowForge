# Draft of the pull request

Created on 2026-12-30 as [PR 19](https://github.com/09Tanish/FlowForge/pull/19), and merged on the same day. It is one branch, because later parts change files of earlier ones. If the owner prefers smaller ones, `git log --first-parent` shows where each part ends.

**Title:** Complete Phase 2, and add the builder, connectors, sign-in and a production setup

## What changes

- **2D:** timeline of each run, dashboards and alerts, 20 scenarios with breakdowns, a script for backups, faster large runs.
- **2E:** schedules with cron or intervals, time zones, missed times and overlaps. A process of its own.
- **3:** a visual editor, versions, starting and watching runs.
- **4:** HTTP and data nodes, encrypted credentials, signed webhooks.
- **5:** sign-in, four roles, users, audit log, limits, headers, a Compose file with HTTPS.

## What to look at

1. **Everybody has to sign in now.** Create the first user with `python -m flowforge_api create-admin <name>`. Scripts that use the API need a token.
2. **Migrations 0008 to 0011.** Their way back refuses to delete schedules, credentials and users, or to forget which runs were emptied.
3. The [provisional choices](../IMPLEMENTATION_DECISIONS.md), and decisions 0014 to 0017. None is accepted yet. The owner accepted 0018: [old data is deleted](../architecture/retention.md), only if `RETENTION_ENABLED` is `true`.
4. **A worker claims several steps of one run together.** It is the only change in the heart of the engine: [why](../IMPLEMENTATION_DECISIONS.md#d-6-several-steps-of-one-run-in-one-transaction-2d3).

## What isn't done

[Remaining work](../REMAINING_WORK.md), [open findings](../TECHNICAL_DEBT.md), [known issues](../KNOWN_ISSUES.md). `API_RETRIES_ENABLED` stays `false`. Nothing is deployed.

## Tests

The [test report](final-test-report.md) has each command with its result.

🤖 Generated with [Claude Code](https://claude.com/claude-code)

https://claude.ai/code/session_01SGN7Wq6RNzrdTfWJEHzPk1
