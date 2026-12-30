# Schedules, executions and accounts in the web interface

**Built, not yet accepted.** The builder has its [own page](builder.md). Screenshots with synthetic data are in
[demonstrations/phase-2e](../demonstrations/phase-2e/).

## Dashboard

The API, PostgreSQL and Redis from `/health` and `/ready`, and the workers and the queue from
[`GET /operations`](../api/operations.md), every 5 seconds. A warning appears for what one look can tell from the column "When to worry";
whether a number grows is left to the reader. There is no history and no chart.

## Credentials and webhooks

- **Credentials**: an admin stores, replaces and disables them; everybody else sees the list. A secret is only in the state of its
  dialog, which is gone when it closes. Without `CREDENTIALS_KEY` the dialog says what to set.
- **Webhooks**: listed like schedules, and linked from the builder. A new or replaced secret is shown once, with a copy button. A
  webhook's page has its address (`NEXT_PUBLIC_API_URL` and the path), how to sign, and the deliveries with their executions. Editors
  change them. Renaming one and changing its size limit are only in the API.

## Schedules

**Schedules** lists them, filtered by workflow and state. The builder of a workflow links to its own. **New schedule** takes a published
workflow, a [cron expression or an interval](../architecture/scheduling.md), the time zone, what to do with missed and overlapping times, and
the input. A schedule's page pauses, resumes, changes and deletes it, and shows what happened at each time, with a link to the run.

- Schedules only create runs while the scheduler runs: `docker compose --profile scheduling up`. The API can't say whether it does. It
  says that a schedule is **overdue** after a minute, and the pages show that.
- All times come from the API. **Show the next times** asks `/schedules/preview`; the browser only formats them, in the zone of the schedule.
- A rule is put into words only for the common forms. Everything else is shown as the cron expression.
- Unchanged input isn't sent back when a schedule is changed, so that the browser can't round its numbers.
- A change somebody else made in the meantime is refused (`If-Match`), and nothing is overwritten.

## Executions

The **Timeline** of a run comes from [`GET /runs/{id}/timeline`](../api/runs.md#timeline). While a run isn't finished and uses a node type
that this release doesn't know, the page says that the engine can't continue it.

## Limits

- The list and the page of an execution say what created it (`trigger` of the [runs API](../api/runs.md)). A continued run also says what it continues.
- Other reasons why the engine sets a run aside are only in its log.
- The list asks for the last result of each schedule separately, 20 requests for a full page.
- The choices of workflows have the first 200.

# Sign-in, users and the audit log

Screenshots with synthetic data are in [demonstrations/phase-5](../demonstrations/phase-5/). The rules of the API are in
[auth](../api/auth.md), and the roles in [security](../architecture/security.md#roles).

- **The access token is only in memory**, in `lib/api.ts`, never in the storage of the browser. At the start the page asks `GET /auth`,
  and, if sign-in is on, gets a token with the cookie. It gets a new one a minute before the old one expires, and after a 401, once, with
  one shared request for all that failed together.
- **The sign-in page appears at the address that was wanted**, so there is no address to return to and nothing that could lead elsewhere.
  If a session ends while somebody works, the sign-in lies over the page, and what wasn't saved is still there for the same person.
- **What a role may not do** isn't offered, with a sentence that says which role it needs. The API decides in every case.
- **With `API_AUTH_ENABLED=false`** nothing of this is shown.

## Content-Security-Policy

`proxy.ts` makes it for every page: scripts need the nonce of that request (no `unsafe-inline`, no `unsafe-eval`), styles come from files,
and requests go to the page's own origin and to `NEXT_PUBLIC_API_URL`, **as it was when the interface was built**. Because of the nonce,
Next.js renders every page on request and none ahead of time. Only `npm run dev` also allows `unsafe-eval`, for its error messages.
Somebody who adds a script, a font or an image from elsewhere has to allow it there.
