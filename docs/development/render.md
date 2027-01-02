# FlowForge on Render

How to run FlowForge on [Render](https://render.com) without a server of your own. [`render.yaml`](../../render.yaml) describes all parts. It was [tried locally](#what-was-tried), but **nobody has deployed it yet**. For a server of your own, see [deployment](deployment.md).

> The scheduler [deletes old data](../architecture/retention.md) here: runs 90 days after their end, for example. That can't be undone.

## What it costs

**About $56 a month**, billed by the second from the moment it is created. These are the [prices](https://render.com/pricing) of 2027-01-02, without taxes and extra traffic:

| Part | A month |
| --- | --- |
| Seven services of $7: proxy, web, API, orchestrator, worker, scheduler, Redis | $49.00 |
| PostgreSQL, the smallest paid size | $6.00 |
| 1 GB for PostgreSQL, and 1 GB for Redis | $0.55 |

The free plan isn't enough: it has no background workers and no disks, and its database ends after 30 days.

## Why it looks like this

- **One address.** The [proxy](../../infrastructure/render/proxy/Caddyfile) is the only public part. The cookie of the sign-in needs the web interface and the API at the same address.
- **Redis as a service of its own.** Render's Key Value is Valkey, which lacks commands of Redis 8 that the engine needs.
- **No deployment by itself.** New code is only deployed when you say so. But if you let Render sync the Blueprint, a change of `render.yaml` in the linked branch is applied at once.

## Start

1. In the [Render Dashboard](https://dashboard.render.com), choose **New > Blueprint** and connect this repository.
2. Choose the branch with `render.yaml`. Render lists what it will create. **Compare the list and the prices with the table above.**
3. Click **Deploy Blueprint**. From here on it costs money. The first start takes several minutes. Until the API has prepared the database, the other parts log errors and try again.
4. Open the service **flowforge-api**, then **Environment**, and copy `FIRST_ADMIN_PASSWORD`.
5. Open the address of the service **flowforge**. Sign in as `admin` with that password, and choose a new one.
6. **Copy `CREDENTIALS_KEY` from the same page to a safe place.** Without it, saved credentials are lost.

## Afterwards

| Task | How |
| --- | --- |
| New code | Read [what to do before an update](deployment.md#update). Then **Manual Deploy**, first for `flowforge-api`, which changes the database, then for the others. |
| Logs | The page **Logs** of each service |
| Backups | Render can restore the database to any moment of the last 3 days on the Hobby plan. For more, make [your own](../architecture/backup-restoration.md). |
| The database is full | Raise `diskSizeGB`, which costs $0.30 for each GB. It can't be made smaller again. |
| Your own domain | Change `CORS_ORIGINS` of `flowforge-api` and `NEXT_PUBLIC_API_URL` of `flowforge-web` to it, and deploy both again |
| Stop paying | Delete the services and the database in the Dashboard. **All data is lost.** |

## What was tried

On 2027-01-02, locally. Every service was built from `render.yaml` and had 512 MB and half a processor, PostgreSQL had 256 MB:

| Check | Result |
| --- | --- |
| Render's own [schema](https://render.com/schema/render.yaml.json) | No errors |
| First start, with all parts at once | Works by itself |
| Sign in with Chromium, replace the password, reload | Works |
| Run a workflow, also after a restart of Redis, worker and orchestrator | Succeeds |
| Store a credential with a generated key | Works |
| Claim other addresses to get around the limit of wrong passwords | Refused |
| Deploy a second time | Works, and the administrator stays as it was |
| Memory at rest | At most 85 MB of each service |

**Not tried:** Render itself. Above all, its documentation doesn't say that it passes on the address of a visitor in `CF-Connecting-IP`. If that is missing, the limit of 100 wrong passwords counts for all people together.
