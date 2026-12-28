# Scheduling

Built for milestone 2E, and not accepted by being built: [decision 0014](../decisions/0014-scheduling.md). The API is
in [schedules](../api/schedules.md), the rules are in `packages/core/flowforge_core/schedules.py`.

A process of its own, `services/scheduler`, creates runs when schedules are due. It never executes anything: it saves a
pending run, as the API does, and the engine finds it. It needs PostgreSQL only. **Redis may be down.**

## One occurrence, one transaction

1. Lock the schedule that is due longest, with `FOR UPDATE SKIP LOCKED`.
2. Lock its workflow, shared, so that it can't be archived in between.
3. Decide: run it, skip it or refuse it.
4. Create the run through `create_run`, with the key `schedule:<schedule>:<time in UTC>`.
5. Save the row in `schedule_occurrences`, whose key is the schedule and the time.
6. Move `next_at`, by the clock of PostgreSQL.

All of it is committed, or nothing. Events are logged after the commit: `schedule.run_created`, `schedule.skipped`
and `schedule.paused`, with IDs and reasons and **never the input**.

The process sleeps until the next schedule is due, at most 5 seconds. So a new or changed schedule is noticed within
that time. An occurrence is usually handled within a fraction of a second after its time.

**Several schedulers may run.** Each takes another schedule, and one occurrence can't be saved twice. Starting a
second one is for availability, not needed for speed. Each has one connection to PostgreSQL.

## Cron expressions

Five fields: minute (0-59), hour (0-23), day of month (1-31), month (1-12 or `jan`-`dec`), weekday (0-7 or
`sun`-`sat`, where 0 and 7 are Sunday). Each field takes `*`, values, lists with `,`, ranges with `-`, and steps
with `/` after `*` or a range.

- If day of month and weekday are both limited, **one of them is enough**, as in every cron: `0 0 13 * fri` is every
  13th and every Friday. A field that starts with `*` doesn't count as limited.
- An expression that never happens, such as `0 0 30 2 *`, is refused when it is saved.
- There are no `@daily` shortcuts, seconds or years.

Intervals are at least 60 seconds and at most 366 days. They count in UTC from the moment when they were saved, so
they don't drift when an occurrence is handled late.

## Daylight saving time

A cron expression means the local time of its zone.

| What happens to the clock | Rule | Example with `30 2 * * *`, Europe/Berlin |
| --- | --- | --- |
| A time doesn't exist (spring) | It runs at the first moment after the gap | 28 March 2027: at 03:00 local, 01:00 UTC |
| Several times fall into one gap | They run once together | `*/15 2 * * *`: once at 03:00 |
| A time exists twice (autumn) | It runs once, the first time | 31 October 2027: at 02:30 summer time, 00:30 UTC |
| The repeated hour with a short cron | The second pass has no occurrences | `*/15 * * * *` pauses for one hour |
| A shift of 30 minutes (Australia/Lord_Howe) | The same rules | `15 2 * * *` on 3 October 2027: at 02:30 local |

Intervals aren't affected. The time zone database is the one of the machine or container.

## Missed times

An occurrence that is **more than 60 seconds late** was missed, because no scheduler worked or PostgreSQL was away.

| `missed` | What happens |
| --- | --- |
| `skip` (default) | None of the missed ones runs. One row says how many there were. |
| `latest` | Only the last one runs, and its row says how many were left out before it. |

There is no option that runs all of them. After a long downtime nothing is computed one by one without a limit: for a
cron expression at most 1,000 missed occurrences are counted, and then the row says "at least". For an interval the
number is exact.

## Overlap and pauses

With `overlap: skip`, an occurrence is skipped while a run that **this schedule** created is pending or running.
[Recovery runs](linked-recovery.md) that a person starts don't count.

| Why it is paused | How it ends |
| --- | --- |
| `by_person` | Resume |
| `workflow_archived` | Never: an archived workflow stays archived. Detected at the next occurrence. |
| `invalid_version` | Resume, after the cause is mended: retries switched off for a version in format 2, or this release can't run the version |

Workers that are too old for format 2 refuse only the one occurrence, and the schedule goes on, because an update
mends it. The scheduler reads `API_RETRIES_ENABLED` like the API. **Both need the same value.**

## Failure cases

| What happens | Result |
| --- | --- |
| The scheduler is killed in the middle | Nothing was saved. The next one does it, once. |
| It is killed after the commit | Everything is saved, and `next_at` has moved. No second run. |
| PostgreSQL is away | It waits and tries again. Afterwards the rules for [missed times](#missed-times) apply. |
| Redis is away | Runs are created. They execute when the engine can send their steps. |
| No scheduler runs | Nothing happens. `overdue` becomes true after 60 seconds. |
| The clock goes back | An occurrence that was handled isn't handled again, only `next_at` moves. |
| One schedule can't be handled, because of a fault | It is left alone for a minute and tried again. The others go on. The log has the schedule and the type of the error. |

## Migration and going back

Migration `0008` adds `schedules` and `schedule_occurrences` and changes no other table. **Update order:** run the
migration, then start the API and the scheduler. The engine needs no change for schedules.

The release before works with the new tables as they are, so going back needs no downgrade. It doesn't create runs
from schedules. `alembic downgrade 0007` **refuses while there is any schedule**, deleted ones included, because
their history would be lost. Delete the rows of `schedules` by hand first if that is meant.

## Tests

`packages/core/tests/test_schedule_rules.py` has the rules, with a comparison against a minute by minute reference.
`tests/integration/test_schedules.py` has the API and the scheduler with a real PostgreSQL: four schedulers at once,
a killed process, downtime, overlap, pause, archive, an outage of PostgreSQL and Redis, and one run that the engine
executes to its end.
