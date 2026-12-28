# Schedules and executions in the web interface

**Built, not yet accepted.** The builder has its [own page](builder.md). Screenshots with synthetic data are in
[demonstrations/phase-2e](../demonstrations/phase-2e/).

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

- The API doesn't say what started a run, so a run of a schedule looks like one started by a person. A continued run says what it continues.
- Other reasons why the engine sets a run aside are only in its log.
- The list asks for the last result of each schedule separately, 20 requests for a full page.
- The choices of workflows have the first 200.
