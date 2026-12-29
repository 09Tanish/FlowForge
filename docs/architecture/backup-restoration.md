# Backup and restoration

**Built in milestone 2D.5:** a [script](#the-script) saves, checks and restores, and `tests/integration/test_backup.py` proves it after every change. Nothing makes backups by itself: [who starts it](#regularly) is up to the operator.
The decision is [0013](../decisions/0013-observability-and-reliability.md).

## What has to be saved

| Data | Needed? | Why |
| --- | --- | --- |
| **PostgreSQL**, the whole database | **Yes** | It holds everything: workflows, versions, runs, attempts, outputs, events, reviews |
| Redis | **No** | Everything in it can be created again from PostgreSQL. Restoring an old Redis would only bring old messages, which are refused. |
| `.env` | Yes, but **separately** | Contains passwords. Without it the containers don't fit the restored data. |
| Release of FlowForge | Write down its commit | The migration level of the database has to fit it |

## Evidence so far

| Evidence | Result | Where |
| --- | --- | --- |
| Redis loses everything, runs go on | PASS, automated | [Failure matrix](delivery-failure-matrix.md), J and M |
| A database with recovery runs is restored in the same server | PASS, throwaway data | [2C.4, section 9](../reviews/phase-2c4-verification.md#9-backup-and-restoration) |
| 2B works with its own backup from before the migrations | PASS, throwaway data | The same |
| Backup **while everything works**, restored in **another** server, with an empty Redis | PASS, 29 of 29 checks, throwaway data, 2026-12-27 | [Below](#the-rehearsal-of-2026-12-27) |
| Backup of a large database, with its duration | **PASS** on 2026-12-28 | 100,001 runs: [backup 17.9 s, restoration with comparison 67.2 s](../benchmarks/phase-2d5.md#backup) |
| A damaged backup is noticed: a changed bit, a missing end, no description, an unreadable file | PASS, automated | `test_a_damaged_backup_is_noticed` |
| Backup during work with the script, restored in another server, then executed on | PASS, automated | `test_a_backup_during_work_is_restored_in_another_server` |
| Point-in-time recovery | **NOT RUN**, not planned before a deployment | [Decisions](#what-a-backup-cant-do) |
| Backup of a real deployment | **NOT RUN**: there is none | – |

## The script

It needs Docker with the running installation, and [uv](../development/setup.md). It asks for no password, because it works through the container of PostgreSQL. `--project` is the name of the Compose project, `flowforge` by default.

```bash
uv run python infrastructure/backup/backup.py backup
```

This writes `backups/flowforge-<UTC time>/` with the file of `pg_dump` and `about.json`: commit, migration, checksum of the file, and the number of rows and a checksum of each table, from the same moment. Everybody can go on working. A folder that ends with `.unfinished` is no backup.
**The file contains all inputs and outputs in plain text.** Only your user may read it. Encrypt it before it leaves the machine, for example with `gpg --encrypt`. The script deletes nothing, also no old backups.

```bash
uv run python infrastructure/backup/backup.py verify backups/<folder>
```

To restore, start an empty PostgreSQL as another project, on another port, and restore into it. The script refuses a database that isn't empty, a damaged file and another major version. At the end it compares every row with the backup.

```bash
POSTGRES_PORT=5533 docker compose -p flowforge-restored up --wait postgres
```

```bash
uv run python infrastructure/backup/backup.py restore backups/<folder> --project flowforge-restored
```

Then follow [Restoration](#procedure) from step 4. This lists all steps that haven't ended and must not be executed twice, so that you can [decide](#what-was-in-progress) about them **before** an orchestrator starts:

```bash
uv run python infrastructure/backup/backup.py in-progress --project flowforge-restored
```

To cancel such a run, start only the API and use `POST /api/v1/runs/{id}/cancel`.

### Regularly

FlowForge doesn't start backups. On Linux, a line for `cron` does, here at 02:00. Check now and then that it worked, and restore one from time to time: only that proves a backup.

```text
0 2 * * *  cd /path/to/FlowForge && uv run python infrastructure/backup/backup.py backup >> backups/log.txt 2>&1
```

## Procedure

**Backup.** FlowForge may go on working. `pg_dump` sees one consistent moment, and blocks nothing but changes of the schema. So: no migration during a backup.

1. Write down the commit and the migration (`alembic_version`).
2. `pg_dump --format=custom` into a file, encrypted, and to another machine. **A backup contains all inputs and outputs** in plain text.
3. `pg_restore --list` has to read it. That is no proof, only a first check.
4. The number of rows of each table and a checksum, from the same snapshot, next to it.

**Restoration.** Always first into an isolated server, never over the damaged one.

1. **Stop the orchestrator, all workers and the API of the old installation.** Processes remember runs by the number of their last event, and a restored database can have the same number with another history. See [known issues](../KNOWN_ISSUES.md).
2. Keep the damaged database. Rename it, don't delete it.
3. A new, empty PostgreSQL **of the same major version**. `pg_restore --exit-on-error --single-transaction`: all or nothing.
4. The [checks](#checks) with nothing but the database.
5. An **empty** Redis, or another name for the stream (`ENGINE_STREAM`).
6. API and web interface. Look at some runs. Still nothing is executed.
7. **Decide what happens to steps that were in progress**, see [the next section](#what-was-in-progress).
8. One orchestrator, then the workers. The orchestrator sends all ready steps again.
9. A new small run has to succeed.

### Checks

| What | How | Must hold |
| --- | --- | --- |
| Migration | `alembic_version` | The one in `about.json`, and the release belongs to it |
| Every row | Number and checksum of each table | Same as in the backup |
| Workflow versions | Try to change one | Refused by the trigger |
| Execution history | Send the events of each run to the core again, as the tests do | Arrives at exactly the saved state |
| Retry times | `steps.retry_at` of waiting steps | Unchanged. Times in the past are normal: those retries are due at once. |
| Outputs | Compare some through the API | Same values and types |
| Recovery relations | `recovers_run_id`, `origin_run_id` | Every one points to a run that exists |
| Keys against repetition | The same `Idempotency-Key` again | Returns the same run, no new one |
| Indexes, constraints, triggers | `pg_dump --schema-only` of both, compared | Same |

### What was in progress

**A restoration takes FlowForge back, but not the world.** That is the real danger, and no check of the database finds it.

| At the moment of the backup | After the restoration | Danger |
| --- | --- | --- |
| Step waits for a retry | Is executed when its time has come, or at once | None that wasn't there before |
| Step running, may be repeated | Lease is over, so it is repeated | None |
| Step running, **must not** be repeated | Fails with `outcome_unknown` | None: a person decides |
| **Step ready, executed after the backup** | **Is executed again**, because FlowForge doesn't know about it | **An outside effect happens twice.** [Shown](#the-rehearsal-of-2026-12-27) in the rehearsal |

The last row can't be prevented by FlowForge alone. Against it: the key of the operation is the same in both executions if the service [supports it](linked-recovery.md), short distances between backups, and, for a restoration after damage, cancelling the runs in progress before the workers start.
The [command `in-progress`](#the-script) lists these steps.

## Redis from PostgreSQL

Nothing has to be done. The orchestrator finds no stream, creates it, marks everything as not sent and sends it again. [Measured in 2A](../benchmarks/phase-2a.md): after Redis has lost everything, the next claim comes after 0.03 seconds in the median, 0.17 at most.
After a restoration, the same path is used.

## The rehearsal of 2026-12-27

One test program did all of it, in a disposable stack in which the switch was open. **29 of 29 checks passed.** An earlier version of the program missed the most important case, because a step had already ended when the backup began. So it now checks the state at that moment first.

| | |
| --- | --- |
| Data | 3,008 runs with 33,035 steps, 72,072 events. Among them format 2, a chain of recovery runs, a review, text and numbers |
| At that moment | One step waited for its retry, two were running, one hadn't begun |
| Backup | While the orchestrator and two workers worked: 0.6 s, 3.9 MiB from a database of 35 MiB |
| Restoration | Into another PostgreSQL server: 0.9 s |

| Checked | Result |
| --- | --- |
| Tables, indexes, constraints and triggers are the same | PASS |
| Every row of all 10 tables is the same, by checksum | PASS |
| Migration `0007`, time of the next attempt, outputs, review | PASS |
| A published version still can't be changed | PASS |
| With an empty Redis and new processes: the waiting run succeeds, and its retry doesn't come too early | PASS |
| The effect before the waiting step isn't repeated | PASS |
| The step that was running and must not be repeated fails, and isn't repeated | PASS |
| **A step that was executed after the backup is executed again** | PASS, **as expected: 2 times** |
| The same `Idempotency-Key` returns the same run | PASS |
| The chain can be continued, and its origin is the first run | PASS |
| A new run ends, no attempt stays open | PASS |

**What it doesn't show:** a large database, a file from another machine, a damaged file, a person who does it by hand, and data of a real installation.

## Before `API_RETRIES_ENABLED` may be opened

The switch stays `false`. After the first use of format 2 or of recovery runs, [only a backup leads back](phase-2c-readiness.md#going-back). So this evidence is proposed as the condition:

| | Evidence | State |
| --- | --- | --- |
| 1 | Backup and restoration of format 2, waiting steps and recovery runs, every row compared | PASS, 29 of 29 checks, throwaway data, 2026-12-27 |
| 2 | The same as an automated test in the repository, so that it stays true after later migrations | PASS, `tests/integration/test_backup.py` |
| 3 | A script that the owner has used, with a file that was restored from another machine | The script exists. **The owner hasn't used it yet.** |
| 4 | Backup and restoration with 100,000 runs, with both durations | [PASS](../benchmarks/phase-2d5.md#backup) |
| 5 | A backup from **right before the switch** exists, and the way back with it was rehearsed | NOT RUN, on the day of the switch |
| 6 | The dashboards or `/metrics` show retries, waiting steps and overdue ones | PASS, [dashboard 6](operational-dashboards.md#6-retries-and-recovery) |
| 7 | The stability test over 8 hours with many retries has passed | [FAIL](../benchmarks/phase-2d5.md#why-the-8-hours-failed) because of the test itself, to be repeated |
| 8 | The owner agrees | Open |

## What a backup can't do

- **Everything since the last backup is lost.** Daily backups can lose a day. With continuous archiving (`pg_basebackup` and the write-ahead log) it would be minutes, but it needs storage and care. Proposed: `pg_dump` for development and the first deployment, archiving is decided in Phase 5, with the hosting.
- **A secret that was removed lives on in old backups.** Delete those backups, and all others [after 30 days](retention.md#removing-the-data-of-one-run). A restored backup has the removed data again.
