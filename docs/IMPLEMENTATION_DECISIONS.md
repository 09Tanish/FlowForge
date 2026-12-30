# Implementation decisions of the continuous run

On 2026-12-28 the owner accepted 2D.1 with its documented limitations, and authorized the local implementation of everything up to Phase 5 without an approval between the milestones.
These are the choices made on the way where the accepted records were silent. They are **provisional defaults, built but not accepted**. The owner reviews them at the end. Accepted decisions 0001 to 0013 stay in force.

## D-1 Node types are listed by the API

`GET /api/v1/node-types` gives every contract of the core: ports, JSON schema of the settings, whether it is repeatable. So the builder has no copy of the node types.

## D-2 Scheduling (2E)

- **A process of its own**, `services/scheduler`, as [planned](architecture/service-responsibilities.md). It is in the Compose profile `scheduling`, so the usual start stays as it was. Several may run: each occurrence is unique in PostgreSQL.
- **Tables:** `schedules` (workflow, **pinned version**, cron or interval, time zone, input, rules, `next_at`, revision) and `schedule_occurrences`, one row for each occurrence that was handled, with its outcome.
- **One transaction** locks a due schedule with `SKIP LOCKED`, saves the occurrence, creates the run with the key `schedule:<schedule>:<time in UTC>`, and moves `next_at`. A crash leaves all of it or nothing.
- **Cron:** five fields, `*`, lists, ranges, steps, names of days and months. If day of month and weekday are both limited, one of them is enough, as in every cron.
- **Time zones:** IANA names. A time that doesn't exist in spring runs at the first moment after the gap. A time that exists twice in autumn runs once, the first time. Intervals count in UTC.
- **Missed times** (`missed`): `skip` (default) runs none, `latest` runs only the last one. There is no option that runs all of them. An occurrence counts as missed if it is more than 60 seconds late. The history says how many were left out.
- **Overlap** (`overlap`): `allow` (default) or `skip` while a run of the same schedule hasn't ended.
- An archived workflow pauses its schedules at the next occurrence, with a reason.
- Smallest interval: 60 seconds.

## D-3 The builder (3)

- React Flow (`@xyflow/react`), in the existing application. Positions are in `metadata.editor` of each node, where the examples already had them. Unknown fields are kept as they are.
- It saves with the revision (`If-Match`). After a conflict it shows both and never overwrites by itself.
- Progress of a run is asked for again while it runs, as today. No WebSockets: nothing needs them yet.

## D-4 Connectors, credentials and webhooks (4)

- **Two node types for HTTP**, because the contract has to say honestly whether a step may be repeated: `http.fetch` (GET, HEAD; repeatable) and `http.send` (POST, PUT, PATCH, DELETE; not repeatable, sends `Idempotency-Key` with the operation).
- **Restrictions:** `http` and `https` only, no addresses of private or local networks unless `CONNECTOR_ALLOWED_PRIVATE_HOSTS` names the host, the checked address is the one that is connected to, no redirects, limits for time and size.
- **Credentials** are encrypted (AES through Fernet) with `CREDENTIALS_KEY`, which is never in the database. Without the key the feature is off. A workflow only has the ID. No API returns a secret. Each credential lists the hosts that it may be sent to.
- **Webhooks:** `POST /api/v1/hooks/{id}`, signed with HMAC-SHA256 over time and body. Five minutes of tolerance, and the ID of the delivery is the key against repetition.
- **Data nodes:** `data.set_fields`, `data.filter`, `data.combine`, `data.get`: paths into JSON, no code.

## D-5 Sign-in and roles (5)

- Users in PostgreSQL, passwords with scrypt from the standard library. Access tokens are JWT for 15 minutes, in memory of the browser. A refresh token in an `HttpOnly` cookie is replaced at each use and can be revoked.
- **Roles:** `viewer` reads, `operator` also starts, cancels and reviews runs, `editor` also changes workflows, schedules and webhooks, `admin` also manages users and credentials and reads the audit log.
- **On by default.** `API_AUTH_ENABLED=false` is refused outside development and test.
- Every change is recorded with its user in `audit_log`, without contents.
- Retention: approved by the owner as [decision 0018](decisions/0018-retention.md), with a few [choices made while building it](decisions/0018-retention.md#chosen-while-building-it).

## D-6 Several steps of one run in one transaction (2D.3)

- **O-7 allowed a trial**, and set the rule: keep it if one large run gains at least 30 % and nothing else loses more than 5 %. The [benchmark](benchmarks/phase-2d3.md) has the numbers.
- **More than O-7 says:** it named saving several results together. That alone gained nothing, because results rarely wait together. So a worker also [claims several steps together](architecture/task-claiming.md#several-steps-of-one-run). Neither changes the order of messages, the rules of the core, leases or attempts.
- [Decision 0010](decisions/0010-distributed-workers.md) had put this off for three reasons. Results don't wait for each other, because a group only forms while the lock is taken. One that is refused doesn't affect the others, because then each is saved alone. A crash still loses only what the worker had in its places.
