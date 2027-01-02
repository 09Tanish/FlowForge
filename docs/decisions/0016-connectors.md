# 0016: Connectors, credentials and webhooks

**Status:** accepted by the owner on 2026-12-30, built. It follows D-4 of the [implementation decisions](../IMPLEMENTATION_DECISIONS.md).

## Context

Phase 4 is the first time that a step talks to something outside, needs a secret, and is started from outside.

## Decision

- Two HTTP node types, because a contract has to say honestly whether a step may be repeated, and four data nodes.
  [Connectors](../architecture/connectors.md) has the rules for destinations and failures.
- The HTTP client is the standard library's. It connects to a checked address and ignores proxies.
- A connector ends by itself within the time of its step. No child process is built.
- Credentials and webhook secrets are encrypted with a key outside the database. `cryptography` is a new dependency.
- A credential is disabled rather than deleted, also while workflows use it, so that a leaked secret can always
  be ended at once.
- A webhook is signed with HMAC-SHA256, starts the newest published version, and the delivery ID is the
  idempotency key of its run. So there is no table of deliveries.
- A 4xx that refuses a request counts as "nothing happened". Every other answer after sending leaves a doubt.

## Consequences

- Any worker may execute an HTTP step, so all of them need `CREDENTIALS_KEY` and the same allowed hosts.
- There is no proxy support, no OAuth, no limit on the rate of deliveries, and no endpoint that tries one node.
- **Entering a result by hand is postponed** again. It changes what a recovery may reuse, which is not a small
  addition: see [connectors](../architecture/connectors.md#what-a-crash-can-mean).
- Migration `0009` adds two tables. Its downgrade refuses while they have rows.
- Nothing was tried against a real provider.
