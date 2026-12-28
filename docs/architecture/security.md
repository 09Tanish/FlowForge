# Security

What protects FlowForge, what doesn't yet, and what has to be decided before several people use it.
[Decision 0017](../decisions/0017-sign-in-and-roles.md) has the reasons.

## Signing in

```mermaid
sequenceDiagram
  participant B as Browser
  participant A as API
  participant P as PostgreSQL
  B->>A: Name and password
  A->>P: Read the user, compare with scrypt
  A->>P: Save the session with the hash of its refresh token
  A-->>B: Access token (15 min, memory), cookie (HttpOnly)
  B->>A: Request with the access token
  A->>P: Is the session still open, and the user enabled?
  B->>A: Refresh with the cookie
  A->>P: Replace the hash
  A-->>B: New access token, new cookie
```

- **Passwords** are saved with scrypt (32 MiB, about 0.1 seconds for each attempt). They have 12 to 128 characters, don't contain the name, and aren't
  one of the most usual words with digits. There is no check against lists of stolen passwords.
- **The access token** is a JWT, signed with `API_AUTH_SECRET` (HS256), and valid for 15 minutes. The browser keeps it in memory only, never in its storage.
- **Every request asks PostgreSQL** whether the session is open and the user enabled. So signing out, disabling and a new role work **at once**, for one short query for each request.
- **The refresh token** is in a cookie that scripts can't read, that only `/api/v1/auth` receives and that other sites can't send. It is replaced with every use. PostgreSQL has
  only its SHA-256. **If an old one is used, the session ends**, because then somebody has a copy. For 30 seconds the one before is accepted, for two tabs that wake up together.
- **A session** ends after 7 days without use, and after 30 days in any case.
- **Wrong passwords:** 10 for one name from one address, 100 for one address, then a pause of 15 minutes. The time and the text of the answer don't tell whether a name exists.

## Roles

Each role may also do what those before it may.

| Role | May |
| --- | --- |
| `viewer` | Read everything except users and the audit log. **Also inputs and outputs of runs.** Check drafts. |
| `operator` | Start, cancel and continue runs, review failures |
| `editor` | Create, change, publish and archive workflows, with their schedules and webhooks |
| `admin` | Users, credentials and the audit log |

The rules are one table in [`auth.py`](../../apps/api/flowforge_api/auth.py). **A request that isn't in it is for administrators only**, unless it only reads. A test calls every
request of the API without a token, so none can be forgotten. Roles count for all workflows: there are no teams, and no rights for one workflow.

The first administrator is created where the API runs, and has to replace the password at the first sign-in:

```bash
docker compose exec api python -m flowforge_api create-admin maria
```

If nobody can sign in any more, the same command with another name helps.

## Every request

| Protection | Rule |
| --- | --- |
| Rate | `API_REQUESTS_PER_MINUTE` for each person, 1,200 by default. Each API process counts for itself, so two of them allow twice as much. |
| Size of bodies | Each request has a limit, checked while reading: see the [API](../api/workflows.md#rules-for-every-request). |
| Large bodies | At most 4 of more than 1 MiB at the same time in each API process. Another one gets `503 too_many_large_requests` with `Retry-After`. |
| Other websites | Only `CORS_ORIGINS`. Changes need the token, which no other page has. |
| Headers | `nosniff`, `no-store`, no referrer, and a Content-Security-Policy that allows nothing |
| Error texts | Never the submitted values, never a stack trace |
| Description of the API | `/docs` and `openapi.json` only outside production |

## Settings

| Variable | Rule |
| --- | --- |
| `API_AUTH_ENABLED` | `true` by default. `false` is refused in production. |
| `API_AUTH_SECRET` | 32 characters or more. The example value is refused in production. A new value makes all access tokens invalid, and browsers get a new one with their cookie. |
| `CORS_ORIGINS` | In production only `https://`. |
| `API_COOKIE_SECURE` | `true` by default: the cookie only goes over HTTPS. `false` is refused in production. `.env.example` has `false` for `http://localhost`. |

## What is saved about people

Name, role, times of sign-in, sessions, and the [audit log](../api/auth.md#the-audit-log). A refused sign-in is only in the log of the process, without the name that was entered, because people type passwords there by mistake.
**Nothing deletes any of it yet**: see below.

## Not protected

- **FlowForge doesn't encrypt connections.** It needs a proxy with HTTPS in front of it before anybody reaches it over a network.
- **`/metrics`, Prometheus, Grafana, PostgreSQL and Redis** aren't for people outside. They listen on `127.0.0.1`.
- **Everybody who is signed in sees all runs** with their inputs and outputs.
- No second factor, no sign-in through another service, no reset of a password by mail. An administrator sets a new one.
- Behind a proxy that the API doesn't trust, all people seem to have one address, and the limit of 100 wrong passwords counts for all of them together. The [production file](../development/deployment.md) sets `FORWARDED_ALLOW_IPS`, and there
  the API can only be reached through the proxy.
- **Policy for retention, removal of sensitive data and credentials:** the owner's [condition](../TECHNICAL_DEBT.md#retention-sensitive-data-and-credentials) before several people use FlowForge. It is **open**.
