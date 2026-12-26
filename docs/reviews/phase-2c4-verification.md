# Phase 2C.4: verification

Date: 2026-12-25. Milestone 2C.4 of [decision 0011](../decisions/0011-retries-and-terminal-failures.md): recovery runs, which continue a failed or cancelled run. Compared with the accepted release
`a94df09`, which is `main` with [PR 15](https://github.com/09Tanish/FlowForge/pull/15). The results for 2C as a whole, T-1 to T-28, are in the [acceptance
record](../acceptance/phase-2c-acceptance.md).

> **Accepted by the owner on 2026-12-26**, together with the [additions](#what-is-more-than-the-design) and with [2C as a whole](../acceptance/phase-2c-acceptance.md). Nothing is switched on:
> `API_RETRIES_ENABLED` is `false`.

> **Limit on independence.** The same AI session designed this, wrote the code and tested it. No other person or separate session has reviewed it.

## In short

| | |
| --- | --- |
| **Built** | Migration `0007`. `GET` and `POST /runs/{run_id}/recovery`. Links in the answers for runs and failures, the filters `recovered` and `chain_of`. Reused results in the engine. A preview, a dialog, the progress and the chain in the web interface. |
| **Existing behaviour** | While the switch is closed, nothing changes except new fields in answers. No row of an existing table is changed by the migration. |
| **Most important finding** | [Engines of 2C.1 to 2C.3 would have reported success for steps they never executed](#an-old-engine-would-have-reported-success). The accepted design said they do no harm. Now PostgreSQL refuses them. |
| **Update from 2B** | [76 checks](#the-update-from-2b) with real containers of three releases. All pass. |
| **Protections broken on purpose** | 93, one at a time. 82 were noticed at once, 10 after [a test was added or made stricter](#what-the-tests-didnt-notice-at-first), and 1 can't change any result. |
| **Tests** | **1,568** instead of 1,468. All earlier ones still exist. |
| **Unfavourable** | Continuing a run with 10,000 steps takes 0.8 s in one transaction. The filter `recovered=true` takes 0.1 s if 50,000 runs were continued. [Benchmark](../benchmarks/phase-2c4.md) |
| **For the owner to decide** | The [additions](#what-is-more-than-the-design) below, [decision 0012](../decisions/0012-fairness-after-an-outage.md), and when the switch is opened |

## What was built

| Part | Where | Described in |
| --- | --- | --- |
| Migration `0007`: links, state `reused`, constraints, triggers | `0007_recovery.py`, `tables.py` | [Lineage](../architecture/recovery-lineage.md) |
| Loading a run that has ended, and creating the one that continues it | `load_ended_run`, `create_recovery_run` in `packages/shared/flowforge_shared/runs.py` | [Linked recovery](../architecture/linked-recovery.md) |
| Preview and creation | `recovery.py` in `apps/api` | [Recovery API](../api/recovery.md) |
| Inputs from reused steps, and one identity for the whole chain | `worker.py` | [Safety](../architecture/recovery-safety.md) |
| The pages | `recovery.tsx`, `run-detail.tsx`, `failure-detail.tsx` in `apps/web` | [Demonstrations](../demonstrations/phase-2c4.md) |

**The core decides, and it wasn't changed.** `continue_run` from 2C.1 says what is reused, what is executed and what a person has to confirm. There is no second state machine.

### What is more than the design

No accepted decision was changed. These things weren't in it:

| Addition | Why |
| --- | --- |
| A trigger that refuses engines from before 2C.4, and the session setting `flowforge.recovery` with which new ones introduce themselves | [Below](#an-old-engine-would-have-reported-success) |
| The column `workers.recovers_runs` | The API can't tell a worker of 2C.3 from a new one otherwise: both know format 2 |
| Triggers that check and protect the links | The rules can't be written as constraints: the run before has ended, has the same version, and the same origin |
| `GET /runs/{run_id}/recovery` | People have to see what would happen before they confirm it |
| The filter `chain_of`, and `origin_run_id` and `skipped_step_count` in answers | To show a chain without following it link by link |
| `ix_runs_origin` and `ix_steps_reused_from` | For that filter, and so that deleting a run doesn't search all steps |

## An old engine would have reported success

The design said that old engines leave recovery runs alone. That had been tested with 2B, which doesn't know the state `reused`. **The engines of 2C.1 to 2C.3 know it, but not where the results are.**
They would have found no outputs, skipped every step after a reused one, and called the run `succeeded`.

The API asks the registry before it creates such a run, but it can't see an orchestrator, or a worker that is started later. So migration `0007` has a trigger: whoever wants to start a recovery run
has to say that it knows them. An old engine gets an error, sets the run aside, and goes on with the others. [Section 6 of the update](#the-update-from-2b) shows it with the real old containers, and
`test_an_engine_that_does_not_know_recovery_runs` for every change.

## The update from 2B

`tests/demos/upgrade.py` starts containers of 2B (`b0cdf9b`), 2C.3 (`a94df09`) and this branch on one database. It printed all of this. Nothing was edited.

- 2B: `b0cdf9b`
- 2C.3: `a94df09`
- 2C.4: `5069cf6`

Running: nothing

#### 1. A database of milestone 2B

- PASS: the migrations of 2B work

Running: api 2B, web 2B

Runs: cancelled 1, failed 5, pending 1, succeeded 21 

#### 2. Backup, then migrations 0005, 0006 and 0007 while the API of 2B runs

Checksums of all rows, in the columns of 2B:

| Tables at | run_events | runs | step_attempts | step_outputs | steps | workflow_versions | workflows |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 0004 | `d0851f7d58b4` | `0189e58867c9` | `7b12fbfd4e1c` | `d4ace157bdc3` | `82e215c8a38a` | `e2afa532485f` | `8542b888c5b3` |
| 0005 | `d0851f7d58b4` | `0189e58867c9` | `7b12fbfd4e1c` | `d4ace157bdc3` | `82e215c8a38a` | `e2afa532485f` | `8542b888c5b3` |
| 0006 | `d0851f7d58b4` | `0189e58867c9` | `7b12fbfd4e1c` | `d4ace157bdc3` | `82e215c8a38a` | `e2afa532485f` | `8542b888c5b3` |
| 0007 | `d0851f7d58b4` | `0189e58867c9` | `7b12fbfd4e1c` | `d4ace157bdc3` | `82e215c8a38a` | `e2afa532485f` | `8542b888c5b3` |

- PASS: every migration kept every row
- PASS: 2B on the tables of 0007: the API shows every run from before

Running: api 2B, orchestrator 2B, worker 2B, web 2B

- PASS: the run that waited goes on
- PASS: 2B on the tables of 0007: new runs end as they should
- PASS: 2B on the tables of 0007: the web interface answers
- PASS: 2B knows neither format 2 nor recovery: [(422, 'invalid_format'), (404, 'not_found')]

#### 3. Replacing one part after the other, with a run in progress each time

Running: api 2B, orchestrator 2B, worker 2C.4, web 2B

- PASS: new workers: the run that was in progress ended
- PASS: new workers: new runs end as they should
- PASS: new workers: the web interface answers

Running: api 2B, orchestrator 2C.4, worker 2C.4, web 2B

- PASS: new orchestrator: the run that was in progress ended
- PASS: new orchestrator: new runs end as they should
- PASS: new orchestrator: the web interface answers

Running: api 2C.4, orchestrator 2C.4, worker 2C.4, web 2B

- PASS: new API: new runs end as they should
- PASS: new API: the web interface answers

Running: api 2C.4, orchestrator 2C.4, worker 2C.4, web 2C.4

- PASS: new web interface: the run that was in progress ended
- PASS: new web interface: new runs end as they should
- PASS: new web interface: the web interface answers
- PASS: 2C.4: the API shows every run from before

The other way round, and with 2C.3:

Running: api 2C.4, orchestrator 2B, worker 2B, web 2C.4

- PASS: API 2C.4, orchestrator 2B, worker 2B: new runs end as they should
- PASS: API 2C.4, orchestrator 2B, worker 2B: the web interface answers

Running: api 2C.4, orchestrator 2C.4, worker 2B, web 2C.4

- PASS: API 2C.4, orchestrator 2C.4, worker 2B: new runs end as they should
- PASS: API 2C.4, orchestrator 2C.4, worker 2B: the web interface answers

Running: api 2C.4, orchestrator 2B, worker 2C.4, web 2C.4

- PASS: API 2C.4, orchestrator 2B, worker 2C.4: new runs end as they should
- PASS: API 2C.4, orchestrator 2B, worker 2C.4: the web interface answers

Running: api 2C.3, orchestrator 2C.3, worker 2C.3, web 2C.4

- PASS: API 2C.3, orchestrator 2C.3, worker 2C.3: new runs end as they should
- PASS: API 2C.3, orchestrator 2C.3, worker 2C.3: the web interface answers

Running: api 2C.4, orchestrator 2C.3, worker 2C.3, web 2C.4

- PASS: API 2C.4, orchestrator 2C.3, worker 2C.3: new runs end as they should
- PASS: API 2C.4, orchestrator 2C.3, worker 2C.3: the web interface answers

Running: api 2C.3, orchestrator 2C.4, worker 2C.4, web 2C.4

- PASS: API 2C.3, orchestrator 2C.4, worker 2C.4: new runs end as they should
- PASS: API 2C.3, orchestrator 2C.4, worker 2C.4: the web interface answers

Running: api 2C.4, orchestrator 2C.4, worker 2C.3, web 2C.4

- PASS: API 2C.4, orchestrator 2C.4, worker 2C.3: new runs end as they should
- PASS: API 2C.4, orchestrator 2C.4, worker 2C.3: the web interface answers

Running: api 2C.4, orchestrator 2C.3, worker 2C.4, web 2C.4

- PASS: API 2C.4, orchestrator 2C.3, worker 2C.4: new runs end as they should
- PASS: API 2C.4, orchestrator 2C.3, worker 2C.4: the web interface answers

#### 4. The new release with the closed switch

Running: api 2C.4, orchestrator 2C.4, worker 2C.4, web 2C.4

- PASS: format 2 is refused: (422, 'invalid_format')
- PASS: recovery is refused: (409, 'retries_not_enabled')
- PASS: recovery is refused: (409, 'retries_not_enabled')
- PASS: the preview says why: retries_not_enabled
- PASS: nothing of 2C is in the database

#### 5. Back to 2B, as long as the switch was never open

Running: nothing

- PASS: undoing 0005 to 0007 works
- PASS: and keeps every row

Running: api 2B, orchestrator 2B, worker 2B, web 2B

- PASS: 2B again: the API shows every run from before
- PASS: 2B again: new runs end as they should
- PASS: 2B again: the web interface answers
- PASS: and forward once more

#### 6. The switch is opened, only in this throwaway stack

Running: api 2C.4, orchestrator 2C.4, worker 2B, web 2C.4

- PASS: a worker of 2B is there: (409, 'workers_outdated')

Running: api 2C.4, orchestrator 2C.4, worker 2C.3, web 2C.4

- PASS: a worker of 2C.3 is there: (409, 'workers_outdated')
- PASS: no recovery run was created

Running: api 2C.4, worker 2C.4, web 2C.4

Run `08b33140-035e-44ec-86fc-13b7385b04bd` of 2B is continued by `26b2f44e-b398-4ed4-b844-b908c5f653a9`: {'pending': 50, 'reused': 11}

Now old processes that the API can't see, or that were started later:

Running: api 2C.4, orchestrator 2B, worker 2C.4, web 2C.4

- PASS: an orchestrator of 2B executes other runs: new runs end as they should
- PASS: an orchestrator of 2B executes other runs: the web interface answers
- PASS: and leaves the recovery run alone, orchestrator 2B

Running: api 2C.4, orchestrator 2C.3, worker 2C.4, web 2C.4

- PASS: an orchestrator of 2C.3 executes other runs: new runs end as they should
- PASS: an orchestrator of 2C.3 executes other runs: the web interface answers
- PASS: and leaves the recovery run alone, orchestrator 2C.3

Running: api 2C.4, orchestrator 2C.4, worker 2B, web 2C.4

- PASS: a worker of 2B executes other runs: new runs end as they should
- PASS: a worker of 2B executes other runs: the web interface answers

Running: api 2C.4, orchestrator 2C.4, worker 2C.3, web 2C.4

- PASS: a worker of 2C.3 executes other runs: new runs end as they should
- PASS: a worker of 2C.3 executes other runs: the web interface answers
- PASS: none of them executed or skipped a step: {'pending': 49, 'ready': 1, 'reused': 11}

Running: api 2C.4, orchestrator 2C.4, worker 2C.4, web 2C.4

- PASS: 2C.4 finishes it: {'reused': 11, 'succeeded': 50}

#### 7. Old API and old web interface, once a recovery run exists

Running: api 2C.4, orchestrator 2C.4, worker 2C.4, web 2C.4

| API | `/runs` | `/runs/{id}` | `/runs/{id}/steps` | `/runs/{id}/events` | `/operations` |
| --- | --- | --- | --- | --- | --- |
| 2B | 500 | 500 | 500 | 200 | 200 |
| 2C.3 | 200 | 200 | 200 | 200 | 200 |
| 2C.4 | 200 | 200 | 200 | 200 | 200 |

#### 8. The way back after that

```text
FAILED: Migration 0007 can't be undone, because the release before it can't read what is saved: 1 recovery runs. Nothing was changed. The only way back is a backup from before the first one: docs/architecture/phase-2c-readiness.md#going-back
```

- PASS: undoing the migrations is refused
- PASS: nothing was changed
- PASS: the tables are still those of 0007
- PASS: the run is still there

#### 9. Backup and restoration

Running: nothing

- PASS: a backup with recovery runs can be restored, with every row

Running: api 2C.4, orchestrator 2C.4, worker 2C.4, web 2C.4

- PASS: the chain is complete
- PASS: 2C.4 on the restored database: new runs end as they should
- PASS: 2C.4 on the restored database: the web interface answers
- PASS: and continues runs
- PASS: its triggers were restored as well

The only way back to 2B: the backup from before the migrations.

Running: api 2B, orchestrator 2B, worker 2B, web 2B

- PASS: 2B on its own backup: the API shows every run from before
- PASS: the run that waited when it was made goes on
- PASS: 2B on its own backup: new runs end as they should
- PASS: 2B on its own backup: the web interface answers
- PASS: what came after the backup is gone: (404, 'run_not_found')

### Old web interfaces

The checks above only ask whether the interface answers. So the real builds were opened in a browser as well, with the runs of the [demonstrations](../demonstrations/phase-2c4.md), among them
recovery runs:

| Web interface | API | Runs without reused steps | A page of the list, or a run, with reused steps | Failures |
| --- | --- | --- | --- | --- |
| 2B | New | Shown | "The API gave an answer this page can't use" | Has no such page |
| 2C.3 | New | Shown | The same | Shown, also the review |
| New | 2C.3 | **Can't be shown**, because the links are missing in the answer | The same | The list, but no single failure |

**Nothing wrong is ever shown**, only an error that says so. For the last line, the API has to be replaced first, and the web interface after it. As long as the switch was never opened, there are no reused steps,
and the old web interface shows everything.

### In which order

1. A backup.
2. Migrations `0005` to `0007`, while the old release goes on.
3. Workers, orchestrator, API, web interface. The old web interface can't show a run with reused steps, and the new one needs the new API.
4. Only when no old process is left: the switch. Not before the owner has decided it.

**What can't be undone:** the first published version in format 2, the first review, and the first recovery run. From each of them on, the migrations refuse to be undone, and only a backup leads back,
without what came after it. Before that, everything can go back, as section 5 shows.

## Broken on purpose

**93 protections were broken one at a time**, 51 in Python and in the migration, and 42 in the web interface. Each time, the tests of this milestone ran until one failed.

| | Python | Web |
| --- | --- | --- |
| Noticed at once | 49 | 33 |
| Noticed only after a test was added or made stricter | 2 | 8 |
| Can't change any result | 0 | 1 |

| Protection | Broken in these ways |
| --- | --- |
| What is executed again | A step that succeeded starts again. A skipped path is decided again. A run that goes on, or another version, is continued. |
| Doubt | None after an interruption or an unknown failure. Every cancelled step is in doubt. A missing confirmation is accepted, or one is enough for all. Any name can be confirmed. |
| Links | A run is continued twice. Any link, a wrong origin, a link to another version or to a run that goes on. Links change later. The source of a result is the run before instead of the one that has it. |
| Damaged data | A lost result, interruption or error code isn't noticed. The state isn't compared with the workflow. |
| Execution | Another identity in each run. Inputs are only searched in the run itself. Old engines aren't refused. A worker doesn't say what it can do. |
| API | The switch, an archived workflow, old workers or a run that succeeded don't matter. Archiving at the same moment. The preview promises too much. Filters ignored or turned round. |
| Migration | A result can disappear. `reused` without a source. Undone although there are recovery runs, or while somebody writes. |
| Web interface | Started twice, without every decision, or with the wrong ones. An uncertain answer looks like a refusal, and the other way round. Doubt, reason, obstacle, age of the results, links or numbers are missing. |

### What the tests didn't notice at first

**The code was right each time, but nothing would have shown a later mistake.** Each has a test now, and the breakage was tried again.

| Breakage | Why nobody noticed |
| --- | --- |
| A lost result before a step that was only **cancelled** isn't noticed. The step would have been skipped, and the new run would have succeeded. | The test had a failed step after the lost result, which the core notices by itself |
| Ports of reused steps are searched in the wrong run | It was noticed, but by a test that never ended. It has a time limit now. |
| Web: it can be started although it has become impossible while the dialog was open. A step that isn't in doubt any more is confirmed. An old error is still shown after opening it again. | The dialog was only tested with a preview that stays the same |
| Web: it can be started again before the new page is there | Only the moment of the click was tested |
| Web: a wrong number of steps, no link to the run after, no link and no filter in the list of failures | Only the other direction, or the browser tests, looked at them |

### The one that can't change any result

The dialog sends the steps that are in doubt instead of those that were ticked. The button only works when both are the same.

## Findings on the way

| Finding | What was done |
| --- | --- |
| [Old engines](#an-old-engine-would-have-reported-success) | Trigger, column, tests |
| The first of three series of the comparison with 2B was 5 to 13 % slower, more than allowed | Repeated in alternation. Over all twelve rounds it is 1.6 to 4.2 %. The reason for the first series wasn't found, so [all are listed](../benchmarks/phase-2c4.md#the-benchmarks-of-2c-once-more). |
| The complete series of browser tests failed once: a link has a new name in this milestone, and an older test still used the old one | The test uses the new name |
| A test of the page of a failure looked at the requests before the second one was sent. It failed once on a busy machine. | It waits now, and still expects exactly these two |
| In the [first CI run](https://github.com/09Tanish/FlowForge/actions/runs/51864023811) of the pull request, `test_a_retry_in_a_run_that_is_always_in_use` failed: times of events weren't in order. The check compared them as text, and a time on a full second, `12Z`, comes after `12.000400Z` as text. **Whether this was the reason in that run can't be proven**, because the old check didn't say which times. | It compares times now and shows the wrong pair. With an event on a full second, the old check fails in the same way and the new one passes. The test then ran six times without a failure. A real step back is only possible if the clock of the machine is set back: each event is written after the one before it was committed. |
| `test_repeating_a_large_value_is_refused_quickly` fails while coverage is measured: 5.7 seconds of CPU time instead of 0.13, with a limit of 5. Its code wasn't changed. | Nothing. The 848 tests ran without coverage, like in CI, and all pass. |
| The report about 2C.3 says that the throwaway copy for the eight expected failures had exactly two changes. There was a third: the text that the test looks for became `0006 (head)`, which avoids the time in the log. | Said here, because accepted records aren't rewritten. The result is the same. |
| The same weakness in this repository | Corrected: the test looks for `(head)` |

## Tests

| | Before | Now | Result |
| --- | --- | --- | --- |
| Core | 660 | 660 | All pass |
| Shared, engine and API without services | 188 | 188 | All pass |
| Integration with PostgreSQL and Redis | 537 | 609 | All pass, in eight parts: 62, 68, 47, 302, 6, 6, 33 and 85 |
| Web | 61 | 83 | All pass |
| End-to-end in a browser | 22 | 28 | All pass: 23 with the switch closed, 5 with it open |
| **Together** | **1,468** | **1,568** | |

**Coverage by the integration tests alone**, lines and branches separately. Processes that a test kills can't report theirs.

| | Lines | Branches |
| --- | --- | --- |
| API | 95.8 %, before 95.0 | 92.1 %, before 91.5 |
| of it `recovery.py`, which is new | 99.3 % (133 of 134). Missing is a line for errors that the checks before it already rule out. | 94.4 % (17 of 18) |
| of it `runs.py` and `failures.py` | 100 % (425 of 425) | 100 % (70 of 70) |
| Shared package | 98.0 %, before 97.9 | 90.2 %, before 90.0 |
| of it `runs.py`, which creates the runs | 99.7 % (285 of 286) | 96.7 % (89 of 92) |
| Engine | 96.0 %, before 95.7 | 89.9 %, before 88.9 |

## Checks

| Check | Result |
| --- | --- |
| Ruff, format and mypy (strict, 140 files), from a fresh checkout | PASS |
| 848 tests without services, from a fresh checkout | PASS |
| 609 integration tests with PostgreSQL 17.12 and Redis 8.12.2, among them those of migrations, Redis delivery, distributed workers, F-24, retries, deadlines, failures and recovery runs | PASS |
| ESLint, Prettier, TypeScript and 83 tests of the web interface, from a fresh checkout | PASS |
| Docker builds and Compose from a fresh checkout, with four workers: all services healthy | PASS |
| 28 end-to-end tests in a browser against that stack | PASS |
| [Ten demonstrations](../demonstrations/phase-2c4.md) with real containers | PASS |
| [Update from 2B, back, backup and restoration](#the-update-from-2b) | PASS, 76 checks |
| [Benchmark](../benchmarks/phase-2c4.md) of recovery runs | Measured. There was no goal. |
| [Goals of 2C](../acceptance/phase-2c-acceptance.md), measured again | PASS over all rounds. **FAIL in the first of three series** against 2B. |
| 93 breakages | PASS, 92 noticed and one explained |
| [T-1 to T-28](../acceptance/phase-2c-acceptance.md) | PASS |
| Links between the documents | PASS |
| CI for this branch | See [PR 16](https://github.com/09Tanish/FlowForge/pull/16) |
| The demonstrations of earlier phases on this machine | NOT RUN: CI repeats them for every change |
| Screen readers, other browsers than Chromium, several machines, Windows and Docker Desktop | NOT RUN: none is available |
| Anything BLOCKED | Nothing |

## Limits

- **If something outside did happen but its result was lost, the run can't be continued** without doing it again. FlowForge says so and never invents a result.
- **A confirmation is the decision of a person, not a proof.** Nobody is recorded with it, because there is no sign-in before Phase 5.
- **Reused results can be old**: prices, times, tokens. The dialog says so.
- **The same identity in the whole chain helps only services that check it.** Nothing is promised to happen exactly once outside.
- No built-in node has effects outside or temporary failures. Everything about them was shown with nodes of the tests.
- Everything ran on one machine with 4 cores.
