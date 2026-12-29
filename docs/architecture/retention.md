# Deleting old data

What [decision 0018](../decisions/0018-retention.md) says about old and sensitive data, and how FlowForge does it.

**It is switched off by default**, because it can't be undone. `RETENTION_ENABLED=true` switches it on. The [production file](../../docker-compose.production.yml) always does.

## What is deleted

| Data | When |
| --- | --- |
| Runs that have ended, with inputs, outputs, attempts, events, review and occurrence | 90 days after their end |
| Failed runs | 90 days after somebody marked them as **resolved** or **ignored**. `open` and `investigating` stay, however old they are. |
| [Runs that continue each other](recovery-lineage.md) | All together, or none. The last one has to be 90 days old, and each failed one reviewed as above, also if a later one succeeded. |
| Occurrences without a run, such as skipped ones | 90 days |
| Sessions of people | 30 days after they ended or expired |
| Audit log | 1 year |

Never deleted: runs that haven't ended, workflows, versions, schedules, webhooks, credentials, users.

**Consequences**

- **An `Idempotency-Key` is forgotten with its run.** The same request or webhook delivery, sent again after more than 90 days, starts a new run.
- The space is used again for new rows. The files of PostgreSQL don't become smaller.
- **A restored backup has the deleted data again** until the next pass, and also what somebody removed by hand.

## How

The [scheduler](../../services/scheduler/README.md) does it, once in an hour. So **nothing is deleted while no scheduler runs**.

- One chain of runs, or 1,000 rows of another table, in each transaction, and only while no schedule is due.
- Locks are taken with `SKIP LOCKED`. What is in use is left for the next pass, so nobody waits. Any number of schedulers may do it at the same time.
- With all runs of a chain locked, it asks again whether they are old enough and reviewed. Continuing or reviewing a run at the same moment waits for that, and then gets `404`.
- If one chain can't be deleted, the error is logged and the pass goes on behind it.
- After a pass that deleted something, the log has `retention.deleted` with the numbers, and never an ID.

**A limit:** PostgreSQL looks for the events of each step again. The largest run, with 10,000 steps, took about 9 seconds [beside another test](../../tests/integration/test_retention.py). Schedules that become due meanwhile start that much later. A chain has 60 seconds: one with more than about six runs of that size isn't deleted, and the log says so each hour.

## Removing the data of one run

For a password or personal data that got into a run by mistake: **Remove the data** on the page of an execution, or [`POST /runs/{id}/empty`](../api/runs.md#remove-the-data-of-a-run). Only administrators may.

It empties the input and all outputs of the run **and of all runs that continue each other with it**, because each has a copy of the input and uses results of the others. States, times, events, error messages and reviews stay. None of these runs can be continued afterwards. The audit log says who did it.

By hand, because FlowForge doesn't do it:

| Where the data may still be | What to do |
| --- | --- |
| The input of a [schedule](../api/schedules.md) | Change the schedule |
| The note of a review | Change the review |
| A draft | Change it |
| A **published version** | Together with somebody else, and written down: disable the trigger `workflow_versions_never_change`, replace the value, enable it again |
| The name of a user | On request: `UPDATE users SET name = ...` for a disabled user. Entries in the audit log then show the new name. |
| **Backups** | Delete those that contain it. All others after 30 days. |
| The rows until PostgreSQL cleans up, and its write-ahead log | `VACUUM runs, step_outputs`, if somebody may get hold of the files |
