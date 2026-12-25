# Phase 2C.3: verification

Date: 2026-12-25. Milestone 2C.3 of [decision 0011](../decisions/0011-retries-and-terminal-failures.md): a list of failed runs, all attempts of a step, and reviews. Compared with
the accepted release `971d3c9`, which is `main` with [PR 14](https://github.com/09Tanish/FlowForge/pull/14).

> **Accepted by the owner on 2026-12-25**, together with the [six details](#what-was-built) that are more exact than the design. They are recorded in
> [decision 0011](../decisions/0011-retries-and-terminal-failures.md#clarifications-of-the-owner).

> **Limit on independence.** The same AI session designed this, wrote the code and tested it. No other person or separate session has reviewed it.

> **It works for everybody who uses FlowForge**, also for runs that failed before. It doesn't need the [switch](../architecture/phase-2c-readiness.md#the-switch) for retries, which stays closed.

## In short

| | |
| --- | --- |
| **Built** | Migration `0006`. `GET /failures` with five filters, `GET /failures/{run_id}`, `PUT /failures/{run_id}/review`, `GET /runs/{id}/steps/{node_id}/attempts`. The page **Failures** with a page for each failure and a form for the review. |
| **Existing behaviour** | Nothing changes. The engine and the core weren't touched, no answer of the API lost or changed a field, and no existing table got a column. |
| **Goal for the speed** | The first page with 100,000 failed runs should take at most 50 ms. It takes **10 ms** in the middle and 15 for 99 %. One of 300 took 98, because of a pause of Python in the measuring process, which the real API doesn't have. [Benchmark](../benchmarks/phase-2c3.md) |
| **Protections broken on purpose** | 101, one at a time. 86 were noticed at once, 13 after [a test was added or made stricter](#what-the-tests-didnt-notice-at-first), and 2 can't change any result. |
| **Tests** | 1,468 instead of 1,406. All pass, and all earlier ones still exist. A test from 2C.2 failed once and [was corrected](#findings-on-the-way). |
| **For the owner to decide** | Nothing new. The [question from 2C.2](phase-2c2-verification.md#for-the-owner-to-decide) stays open until the switch is opened. |

## What was built

| Part | Where | Described in |
| --- | --- | --- |
| Migration `0006`: the table `run_reviews`, three indexes and statistics | `0006_failures.py`, `tables.py` | [Tables](../architecture/database-schema.md) |
| List, details and reviews | `failures.py` in `apps/api` | [Failures API](../api/failures.md) |
| All attempts of a step, in pages | `runs.py` in `apps/api` | [Runs API](../api/runs.md#all-attempts-of-a-step) |
| The pages, and a link from a failed execution | `failure-list.tsx`, `failure-detail.tsx`, `failure-text.tsx` in `apps/web` | [Demonstration](../demonstrations/phase-2c3.md) |

**There is no second place for failures.** The list is worked out from the runs and their attempts for each request, so it can't disagree with them.

**No accepted decision was changed.** These details are more exact than the design, or were added:

| Detail | Why |
| --- | --- |
| With a reason and a code, the **same** step must have both | Otherwise a run would be found in which one step was refused and another one ran out of retries. `deadline_exceeded` belongs to the run, so there the code may be that of any step. |
| `open` with a note is refused | An open failure has no row, so the note would get lost without a word |
| A review has at most 32 KiB as JSON | Enough for 2,000 characters in any notation. Every body has a limit. |
| The run isn't locked for a review | A failed run never changes |
| Statistics about codes and reasons | Found by the [measurement](../benchmarks/phase-2c3.md#a-code-and-a-reason): 230 ms without, 14 with them |
| The form warns if somebody else has changed the review meanwhile | The last change wins, and nobody could see what was there before |

**Left out on purpose, because it belongs to 2C.4:** the filter `recovered`, the fields `recovers_run_id` and `recovered_by_run_id`, what a recovery would do, and the button that continues a run. The
interface says that it isn't built. Adding them later breaks nothing.

## Test plan

| | Covered by | Result |
| --- | --- | --- |
| T-3 The run is in the list of failures | `test_every_kind_of_failure`: one real run for each of the eight reasons, through the engine. A new reason makes this test fail until it has an example. | PASS |
| Only failed runs | `test_only_failed_runs_are_failures`: successful, cancelled, and still running with a failed step | PASS |
| Filters | `test_a_reason_and_a_code_belong_to_the_same_step`, `test_a_deadline_and_a_failed_step`, `test_failures_of_one_workflow`, `test_what_a_list_refuses` | PASS |
| Pages | `test_runs_that_failed_at_the_same_moment`: no page repeats a failure or leaves one out. The benchmark reads 1,000 pages. | PASS |
| Steps | `test_very_many_failed_steps`, `test_failures_of_two_versions`, `test_failures_from_before_the_reasons_were_saved`, `test_a_release_that_does_not_know_the_node` | PASS |
| Attempts | `test_all_attempts_of_a_step`, `test_attempts_that_do_not_exist` | PASS |
| Reviews | `test_a_failure_is_reviewed`, `test_what_a_review_refuses` (10 cases), `test_the_longest_note`, `test_a_review_needs_json`, `test_several_people_review_at_the_same_time`, `test_a_review_that_cannot_be_saved` | PASS |
| Migration | `test_undoing_the_reviews_waits_and_is_refused`, and the tests of all migrations up, down and beside each other | PASS |
| T-27 Broken protections | [Below](#broken-on-purpose) | PASS |
| T-18, T-24, T-25 | Recovery runs are 2C.4 | NOT RUN |

All of them use a real PostgreSQL, and failures that the real parts of the engine produced.

## Broken on purpose

**101 protections were broken one at a time**, 65 in Python and in the migration, and 36 in the web interface. Each time, the tests of this milestone ran until one failed.

| | Python | Web |
| --- | --- | --- |
| Noticed at once | 57 | 29 |
| Noticed only after a test was added or made stricter | 6 | 7 |
| Can't change any result | 2 | 0 |

| Protection | Broken in these ways |
| --- | --- |
| List | Other runs. Runs without a review are missing. Wrong version, order or name. No order between equal times. |
| Pages | A failure appears twice or never. Never or always another page. One too many. |
| Failed steps | Other attempts. A wrong number. Counted or limited for the whole page instead of each run. All of them. Wrong order. |
| Filters | Each of them ignored. A deadline is searched in the steps. Codes of other attempts count. Reason and code of different steps. |
| Answer | Wrong number of lost attempts. Without the reason, the error of the run, or the reference. |
| Reviews | Runs that didn't fail. A note gets lost silently. `open` is saved, or removes all reviews. The first review, its note or its time stays. Two at once collide. Unknown fields, any length, text that PostgreSQL can't store, any size. Values of the request appear in the answer. |
| Attempts | Of all steps. Wrong order. One appears twice. Never or always another page. A missing step or run looks like something else. |
| Migration and table | The way back deletes reviews, or doesn't wait for somebody who writes one. The statistics or an index are missing or wrong. The table accepts `open`, or a note of any length. A review keeps its run from being deleted. |
| Web interface | Filters that aren't in the address, get lost, can't be removed or aren't sent. What the API doesn't know looks like an outage. The deadline, the reason, the error, the review or further steps aren't shown. A note is lost after an error. No warning before replacing what somebody else wrote. Saved twice. Unreadable answers are accepted. |

### What the tests didn't notice at first

**The code was right each time, but nothing would have shown a later mistake.** Each has a test now, and the breakage was tried again.

| Breakage | Why nobody noticed |
| --- | --- |
| Two breakages: the names come from another version of the workflow | No test had two versions |
| A page that is just full promises another one. The same for attempts. | The tests followed the pages to the end, and an empty last one looked right |
| Steps that failed at the same moment have no fixed order | They never did in a test |
| A run is found by the code of an earlier attempt that was tried again | No test asked for such a code |
| Web: the button doesn't say whether the attempts are open, and an attempt is shown without its error | Only the first words were compared |
| Web: a review that was saved here hides later changes by others, or can be sent twice | Only the first moment after saving was tested |
| Web: notes of any length can be written | The API refuses them, but only after everything was typed |
| Web: two answers that the interface can't read are accepted | Only right answers were tested |

### The two that can't change any result

| Breakage | Why |
| --- | --- |
| The names are read from all versions of the workflow | They are looked up by version afterwards, so the additional ones are never used. It only costs time. |
| The model of a review isn't `strict` | Pydantic doesn't turn numbers into text without it either, and the status accepts only its four values. It stays, because all models of requests have it. |

## Findings on the way

| Finding | What was done |
| --- | --- |
| The filter for a frequent code with its reason took 230 ms | Statistics in the migration. A test fails without them. |
| A page with 20 different workflows of 10,000 steps each takes half a second, because the names of the steps are only in the workflows | [Known limit](../KNOWN_ISSUES.md). Unlikely, and nothing else waits meanwhile. |
| A browser test opened the list before its run had failed | The test was wrong and waits now. The page looks for new failures every 15 seconds. |
| `test_a_failure_cannot_be_saved_in_time` from 2C.2 failed once, beside three other parts of the tests | The test was wrong. It cut the worker off as soon as the step was running, sometimes before the node had begun, so the node was first called by the other worker. It waits for the call now, and so does the test beside it. |
| Single requests of 100 ms in the benchmark | [Pauses of Python](../benchmarks/phase-2c3.md#the-list) in the measuring process. The real API has none, so nothing was changed. |

## The accepted release on the new tables

An update never replaces everything at once, and going back must be possible.

| Check | Result |
| --- | --- |
| The code and the tests of the accepted release `971d3c9`, with migration `0006` added: 332 of its 498 integration tests | 324 pass. The other 8 fail as they have to: [see below](#the-eight-expected-failures). |
| The other 166, repeated before the acceptance: workflow formats and the container (46), several containers (6), runs that are always in use (33), retries (81) | All pass |
| Every row of eight tables, before and after `0006`, and after undoing it. Compared by the checksum of its text. | The same |
| Going back while there are reviews | Refused, says how many, and changes nothing |
| Going back without reviews | Works, and removes only what `0006` added |

Old and new processes together weren't tried again, because the engine is the same in both releases.

### The eight expected failures

All are in `test_migrations.py` and know only the tables of their own release. To show that there is no other reason, they were repeated in a throwaway copy with exactly two changes: the latest
migration is called `0006`, and the comparison of the tables lists each difference by name instead of failing. Then **all 13 tests of the file pass**, and the differences are only what `0006` adds:
the table `run_reviews`, `ix_runs_failed`, `ix_step_attempts_failed` and `ix_step_attempts_failed_code`. Every table, column, constraint and index of the old release is still there.

One of them failed once in that copy too, for a reason of its own: it looks for the text `0006` in an output that also has the time, and the time was `20:49:31.000699`. The test of this
repository has the same weakness. It is corrected with 2C.4.

## Tests

| | Before | Now | Result |
| --- | --- | --- | --- |
| Core | 660 | 660 | All pass |
| Shared, engine and API without services | 188 | 188 | All pass |
| Integration with PostgreSQL and Redis | 498 | 537 | All pass, in eight parts: 62, 68, 47, 234, 6, 6, 33 and 81 |
| Web | 42 | 61 | All pass |
| End-to-end in a browser | 18 | 22 | All pass |
| **Together** | **1,406** | **1,468** | |

In the complete series, two tests failed: the one from 2C.2 [above](#findings-on-the-way), and the list of all endpoints, which didn't have the four new ones yet. Both were corrected and
repeated. The list is the only expectation of an earlier test that grew, besides the latest migration and its table.

**Coverage by the integration tests alone**, lines and branches separately. Processes that a test kills can't report theirs.

| | Lines | Branches |
| --- | --- | --- |
| API | 95.0 %, before 92.6 | 91.5 %, before 86.0 |
| of it `failures.py`, which is new | 100 % (123 of 123) | 100 % (26 of 26) |
| of it `runs.py`, with the attempts | 100 % (274 of 274) | 100 % (40 of 40) |
| Shared package | 97.9 % | 90.0 % |
| Engine, not changed | 95.7 % | 88.9 %. Before 89.2, because killed processes report differently each time. |

## Checks

| Check | Result |
| --- | --- |
| Ruff, format and mypy (strict, 134 files), from a fresh checkout | PASS |
| 848 tests without services, from a fresh checkout | PASS |
| 537 integration tests with PostgreSQL 17.12 and Redis 8.12.2, among them those of Redis delivery, distributed workers and F-24 | PASS |
| ESLint, Prettier, TypeScript and 61 tests of the web interface, from a fresh checkout | PASS |
| Compose from a fresh checkout, with four workers: all services healthy | PASS |
| 22 end-to-end tests in a browser against that stack | PASS |
| [Demonstration](../demonstrations/phase-2c3.md), with a real failure through API, engine and web interface | PASS |
| [Benchmark](../benchmarks/phase-2c3.md) with 100,000 failed runs | PASS |
| 101 breakages | PASS, 99 noticed and two explained |
| The accepted release on the new tables | PASS |
| Links between the documents | PASS |
| CI for this branch | See [PR 15](https://github.com/09Tanish/FlowForge/pull/15) |
| T-18, T-24 and T-25, recovery runs | NOT RUN: they belong to 2C.4 |
| The demonstrations of earlier phases on this machine | NOT RUN: CI repeats them for every change |
| Screen readers, other browsers than Chromium, several machines, Windows and Docker Desktop | NOT RUN: none is available |
| Anything BLOCKED | Nothing |

## Limits

- **Nobody knows who wrote a review.** There is no sign-in before Phase 5. For the same reason everybody who reaches the API can read and change all of them.
- **A review has no history.** The last change replaces the one before.
- **A failed run can't be continued yet.** A new run has to do everything again.
- Everything ran on one machine with 4 cores.

## What is missing for 2C.4

2C.4 is the [recovery run](../architecture/dead-letter-management.md#recovery-runs): migration `0007`, `POST /runs/{id}/recovery` with its confirmations, loading reused results in the engine, and the
button. Then the acceptance of 2C as a whole, and the decision about the switch. The rules exist in the core since 2C.1.

**Before it starts:** the owner's acceptance of 2C.3 and an approval of its own.
