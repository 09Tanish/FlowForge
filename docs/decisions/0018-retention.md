# 0018: Retention, sensitive data and credentials

**Status: proposed. Waiting for the owner. Nothing deletes anything yet.**

[Decision 0007](0007-persistence.md) asked for this policy before several people use FlowForge.

## Proposal

| Data | Kept for | Then |
| --- | --- | --- |
| Runs that have ended, with inputs, outputs, attempts and events | **90 days** after their end | Deleted. A [chain of recovery runs](../architecture/recovery-lineage.md#deleting-old-runs) only as a whole, counted from the end of the last one. |
| Failed runs that nobody has reviewed | Until they are reviewed, then 90 days | The same |
| Occurrences of schedules | 90 days | Deleted |
| Workflows and published versions | For good | Archived, never deleted, because runs refer to them |
| Users | For good, disabled | The name is replaced on request, the entries in the log stay |
| Sessions that have ended | 30 days | Deleted |
| Audit log | 1 year | Deleted |
| Backups | 30 days | Deleted by whoever runs the server |

- **Who may see it.** Everybody who may sign in sees all inputs and outputs. So only people who may see all of it get a user. Rights for single workflows would be a feature of its own.
- **Sensitive data by mistake.** An administrator can empty the inputs and outputs of one ended run. States and times stay, and the audit log says who did it. In a published version the setting is replaced in the database under supervision, and the event is written down.
  Backups that contain it are deleted early.
- **Credentials** are only in the store, encrypted, with the hosts they may be sent to. They are replaced once a year, and at once when somebody leaves who knew them. `CREDENTIALS_KEY` is kept apart from the backups.

## What has to be built after the approval

A job that deletes in small portions, the button that empties one run, and tests that no run in progress and no half of a chain is ever deleted. **None of it exists**, because deleting can't be undone and the times are the owner's choice.

## Questions for the owner

1. Are 90 days for runs and 1 year for the audit log right? Laws or contracts may ask for something else.
2. May every user see all inputs and outputs?
3. Who may empty a run: only administrators?
