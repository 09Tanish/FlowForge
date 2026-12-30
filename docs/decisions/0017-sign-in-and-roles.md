# 0017: Sign-in, roles and audit log

- **Status:** Accepted by the owner on 2026-12-30, built.
- **Belongs to:** Phase 5. Carries out D-5 of the [implementation decisions](../IMPLEMENTATION_DECISIONS.md).
- **Details:** [security](../architecture/security.md), [API](../api/auth.md).

## Context

Anyone who could reach the API could do everything, and nobody could tell who did. The build plan asks for JWT and roles.

## Decision

1. **Short JWT, and a session in PostgreSQL** that every request checks. Disabling somebody works at once.
2. **A refresh token in an HttpOnly cookie**, replaced with each use. An old one ends the session.
3. **scrypt** from the standard library, with its effort saved beside each password.
4. **Four roles, each including the ones before**, in one table by request. Unknown changes are for administrators.
5. **The audit log is written in the transaction of the change**, for every request of somebody who is signed in. Never contents.
6. **On by default.** Off only outside production, for tests and demonstrations.
7. **Users are disabled, never deleted**, because the log names them.

## Consequences

- One more short query for each request.
- **After an update, somebody has to create the first administrator**, and `.env` needs `API_AUTH_SECRET`. Compose says so.
- Scripts that use the API have to sign in. There are no keys for programs yet.
- Three tables that only grow. The policy for retention has to include them.

## Not chosen

- **Trusting the JWT alone.** Saves the query, but somebody who was disabled could go on for 15 minutes.
- **Only a cookie, without JWT.** Simpler, but every change would need its own protection against other websites, and the plan asks for JWT.
- **argon2.** Slightly better against special hardware, for another dependency.
- **Rights for each workflow, teams.** Nobody asked for them yet.
- **Counting requests in Redis**, for all API processes together. Then an outage of Redis would touch every request.
