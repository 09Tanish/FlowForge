# Backup and restoration

**A plan, with one rehearsal.** There is no script for backups in FlowForge yet, and no schedule. The proposed procedure below was carried out once, with throwaway data: [what was proven](#the-rehearsal-of-2026-12-27).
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
| Backup of a large database, with its duration | **NOT RUN** | Milestone 2D.5 |
| A damaged backup is noticed | **NOT RUN** | Milestone 2D.5 |
| Point-in-time recovery | **NOT RUN**, not planned before a deployment | [Decisions](#what-a-backup-cant-do) |
| Backup of a real deployment | **NOT RUN**: there is none | – |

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
| Migration | `alembic_version` | `0007`, and the release belongs to it |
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
**Proposed for 2D.5:** a documented query that lists all runs in progress whose next steps have outside effects.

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
| 2 | The same as an automated test in the repository, so that it stays true after later migrations | NOT RUN, 2D.5 |
| 3 | A script that the owner has used, with a file that was restored from another machine | NOT RUN, 2D.5 |
| 4 | Backup and restoration with 100,000 runs, with both durations | NOT RUN, 2D.5 |
| 5 | A backup from **right before the switch** exists, and the way back with it was rehearsed | NOT RUN, on the day of the switch |
| 6 | The dashboards or `/metrics` show retries, waiting steps and overdue ones | NOT RUN, 2D.1 |
| 7 | The stability test over 8 hours with many retries has passed | NOT RUN, 2D.5 |
| 8 | The owner agrees | Open |

## What a backup can't do

- **Everything since the last backup is lost.** Daily backups can lose a day. With continuous archiving (`pg_basebackup` and the write-ahead log) it would be minutes, but it needs storage and care. Proposed: `pg_dump` for development and the first deployment, archiving is decided in Phase 5, with the hosting.
- **A secret that was removed lives on in old backups.** Belongs to the [policy](../TECHNICAL_DEBT.md#retention-sensitive-data-and-credentials) that is still missing.
