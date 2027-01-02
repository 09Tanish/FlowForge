# 0018: Retention, sensitive data and credentials

**Status: accepted by the owner on 2026-12-29.** Built: [deleting old data](../architecture/retention.md).

[Decision 0007](0007-persistence.md) asked for this policy before several people use FlowForge.

## Decision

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

## Answers to the open questions

The owner approved the proposal as it was: 90 days for runs, 1 year for the audit log, every user sees all inputs and outputs, and only administrators empty a run.

## Chosen while building it

**Emptying a run empties its whole chain.** This is more than "one run" above. The others have a copy of the input and use its results, so the data would still be there. The owner confirmed this on 2026-12-29.

The owner accepted the rest on 2026-12-30. The first four delete less than the text above allows.

- **Off by default**, and on in the production file. Existing data of a development installation stays.
- **Reviewed** means `resolved` or `ignored`. A failure that somebody still investigates stays.
- **In a chain, each failed run needs a review**, also if a later one succeeded.
- An occurrence with a run is deleted together with that run, and not before.
- Replacing the name of a user, a value in a published version, and deleting backups [stay work by hand](../architecture/retention.md#removing-the-data-of-one-run).
