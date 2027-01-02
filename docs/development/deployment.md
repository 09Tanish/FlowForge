# Deployment and operation

How to run FlowForge on one server with HTTPS. Without a server of your own, see [Render](render.md). The files were [tried locally](#what-was-tried), but **nobody has deployed them yet**.

> The scheduler [deletes old data](../architecture/retention.md) here: runs 90 days after their end, for example. That can't be undone.

## What it looks like

```mermaid
flowchart LR
  B[Browser, webhooks] -- HTTPS --> P[Proxy: Caddy]
  P -- "/api/" --> A[API]
  P --> W[Web]
  A --> D[(PostgreSQL)]
  A --> R[(Redis)]
  O[Orchestrator] --> D & R
  K[Workers] --> D & R
  S[Scheduler] --> D
  K -- "HTTP nodes" --> X[Services outside]
```

Only the proxy has ports. [`docker-compose.production.yml`](../../docker-compose.production.yml) takes them from everything else, sets `ENVIRONMENT=production`, starts the scheduler, and removes rights that the containers don't need.

## Before the first start

You need a server with Docker Engine 25 or newer and Compose 2.24 or newer, a name such as `flowforge.example.com` that points to it, and open ports 80 and 443. The [measurements](../architecture/capacity-planning.md) were made with 4 cores and 16 GB.

Create the settings on the server. Nobody else may read the file:

```bash
umask 077 && cat > .env.production <<EOF
SITE_ADDRESS=flowforge.example.com
POSTGRES_USER=flowforge
POSTGRES_DB=flowforge
POSTGRES_PASSWORD=$(openssl rand -hex 32)
REDIS_PASSWORD=$(openssl rand -hex 32)
API_AUTH_SECRET=$(openssl rand -hex 32)
CREDENTIALS_KEY=$(openssl rand -base64 32 | tr '+/' '-_')
EOF
```

**Keep a copy of this file in a safe place, apart from the backups.** Without `CREDENTIALS_KEY`, the saved credentials are lost. All other settings are in [setup](setup.md#settings). `API_RETRIES_ENABLED` stays unset, which means off.

## Start

All commands below use the same two files, so save them for this shell:

```bash
export COMPOSE_FILE=docker-compose.yml:docker-compose.production.yml COMPOSE_ENV_FILES=.env.production
```

```bash
docker compose up -d --build --wait
```

The proxy gets a certificate by itself. Then create the first administrator, who has to replace the password at the first sign-in:

```bash
docker compose exec api python -m flowforge_api create-admin maria
```

## Watch it

| Question | Where |
| --- | --- |
| Is everything running? | `docker compose ps`. Every service has a health check. |
| Is the API ready? | `https://<address>/api/v1/ready` |
| What are the workers doing? | The **Dashboard** in the web interface |
| Numbers, dashboards, alerts | Add `:docker-compose.monitoring.yml` to `COMPOSE_FILE`: see [monitoring](monitoring.md). Both listen on `127.0.0.1` only, so use an SSH tunnel. |
| What happened? | `docker compose logs api worker orchestrator`. One JSON line for each event, at most 50 MB for each container. |
| Who changed what? | The page **Audit log**, for administrators |

**Nothing sends alerts to people.** The rules exist, but where they go has to be decided.

## Backups

Every night, for example with cron on the server, and copied to another machine. The file has all inputs and outputs in plain text, so encrypt it first:

```bash
uv run python infrastructure/backup/backup.py backup --env-file .env.production
```

[Backup and restoration](../architecture/backup-restoration.md) has the check, the restoration and what to do with steps that were in progress. **Rehearse a restoration once before you rely on it.** **Delete backups after 30 days yourself**: the [policy](../decisions/0018-retention.md) says so, and nothing does it for you.

## More workers

```bash
docker compose up -d --scale worker=4 --wait
```

Each worker has 4 places and 7 connections to PostgreSQL, which accepts 100 from everybody. The alert *PostgreSQL connections* warns before that. [Capacity planning](../architecture/capacity-planning.md) says when more workers stop helping.

## Update

1. Read what changed, above all new migrations and settings.
2. Make a backup, and check it with `backup.py verify`.
3. Get the new release, and write down the old commit.
4. `docker compose up -d --build --wait`. The migrations run first. Interrupted steps continue, and those that must not be repeated wait for a [decision](../architecture/recovery-safety.md).
5. Look at the **Dashboard** and start a workflow.

The interface can't be reached for a few seconds. [Updating without a pause](../architecture/distributed-workers.md#updating-to-a-new-version) needs several of each process.

**Going back:** the old code only works with the old database. The migrations have a way back, but it refuses to lose data: users, schedules, credentials, and which runs were emptied. So the safe way is to restore the backup into an empty installation of the old release. Whatever happened since then is lost.

## Replace secrets

| Secret | How | What happens |
| --- | --- | --- |
| `API_AUTH_SECRET` | New value, then `up -d` | Browsers get a new token by themselves |
| `CREDENTIALS_KEY` | [Old and new key together](../api/credentials.md#the-key) | Each secret has to be entered again |
| `REDIS_PASSWORD` | New value, then `up -d` | A short pause |
| `POSTGRES_PASSWORD` | First `ALTER ROLE` in the database, then the new value, then `up -d` | A short pause |
| Password of a person | Page **Users** | All of their sessions end |

## If something is wrong

| What you see | Do |
| --- | --- |
| Nobody can sign in | `create-admin` with another name |
| Executions stay pending | Is the orchestrator healthy, and at least one worker? |
| `503 database_unavailable` | `docker compose logs postgres`. Work goes on by itself once it is back. |
| The disk is full | [Old runs](../architecture/retention.md) are deleted after 90 days, not when space is needed. Free space elsewhere first. **Never delete a volume.** |
| A step is *in doubt* | [Continue a failed execution](../architecture/recovery-safety.md) after you have looked outside |

## What was tried

On 2026-12-28, locally, with the address `localhost` and a certificate from Caddy itself:

| Check | Result |
| --- | --- |
| All containers become healthy, only the proxy has ports | PASS |
| First sign-in, forced new password, secure cookie | PASS |
| Create and publish a workflow, signed webhook over HTTPS starts it | PASS |
| `/docs` and `openapi.json` don't exist, no access without signing in | PASS |
| No password and no credential in any log | PASS |
| 12 wrong passwords with faked `X-Forwarded-For` | Refused from the 11th on: PASS |
| 12 MB body | 413: PASS |
| `down` and `up` keep the data | PASS |
| A public certificate, a real name, a real server, an update of a real installation | **NOT RUN** |

## Not included

- **One server.** If it fails, FlowForge is away until it is back. PostgreSQL and Redis have no second copy.
- Point-in-time recovery: at most the time since the last backup is lost.
- A firewall, updates of the operating system, protection against floods of requests.
- Known [vulnerabilities in the base images](../TECHNICAL_DEBT.md#f-16-known-vulnerabilities-in-the-container-images) that have no correction yet.
