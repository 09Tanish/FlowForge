# Recovery lineage

How runs that [continue each other](linked-recovery.md) are linked, and why that is always a chain.

```mermaid
flowchart RL
  C["Run 3<br/>recovers: 2<br/>origin: 1"] -->|recovers| B["Run 2<br/>recovers: 1<br/>origin: 1"]
  B -->|recovers| A["Run 1<br/>recovers: –<br/>origin: –"]
  C -.->|"origin, and result of load"| A
```

| Column | Meaning | Changes |
| --- | --- | --- |
| `runs.recovers_run_id` | The run directly before | Never |
| `runs.origin_run_id` | The first run of the chain. Together with the node, it is the [identity of an operation](recovery-safety.md#guaranteed). | Never |
| `steps.reused_from_run_id` | The run in which the step really succeeded, which may be any run before | Never: a reused step has no further state |

`recovered_by_run_id` in the API isn't a column. It is found through the unique index, so the old run doesn't have to be changed.

## Why it is a chain

| Not possible | What prevents it, in PostgreSQL |
| --- | --- |
| Two runs that continue the same one (a tree) | `uq_runs_recovers_run_id`, unique |
| A circle | `recovery_links_are_right`: when a run is inserted, the one before must exist and have ended. `recovery_links_never_change`: no link can be changed later. So links only lead to older runs. |
| A link to a run that is in progress or succeeded | The same trigger |
| A link to another workflow or version | The same trigger |
| A wrong first run | The same trigger: it must be that of the run before, or the run before itself |
| Half a link, or a recovery run with an `Idempotency-Key` | `ck_runs_recovery` |
| A reused step without its source, or a source without that state | `ck_steps_reused_from_run_id` |
| A source that doesn't exist, or that is deleted while it is needed | `fk_steps_reused_from`, and `fk_runs_recovers_run_id_runs` |

The API can't cause any of these either. The rules are in the database, so that a mistake in a later release can't break old chains. `test_the_database_allows_only_a_chain` tries each of them.

## Reading a chain

`GET /runs?chain_of={any run of it}` finds the first run, then all runs with that origin through `ix_runs_origin`. Those are two lookups in an index, whatever the length: no recursion and no limit.
[Measured](../benchmarks/phase-2c4.md#long-chains) with 1,001 runs.

The web interface shows the chain on the page of every run and failure that belongs to one, with the number, state and time of each run.

## Migration 0007

| Added | |
| --- | --- |
| `runs` | Two columns with foreign keys, the check, the unique index, `ix_runs_origin`. `idempotency_key` may be null now, but only for recovery runs. |
| `steps` | State `reused`, `reused_from_run_id` with its check and foreign key, `ix_steps_reused_from` |
| `workers` | `recovers_runs`: see [old processes](linked-recovery.md#old-processes) |
| Triggers | The two about links, and `recovery_runs_need_a_new_engine` |

- No row that exists is changed. `test_recovery_changes_nothing_that_was_saved_before` compares all of them.
- **Undoing it is refused as soon as one recovery run exists**, with their number, and changes nothing. It waits for transactions that are just creating one. Without any, it can be undone.
- `ix_steps_reused_from` serves only the check when somebody deletes a run. Nothing does that today, but without it every deletion would read the whole table.

## Deleting old runs

Nothing deletes runs today. When that is built, **a chain has to be deleted as a whole**, the latest run first, or not at all. The foreign keys refuse everything else.
