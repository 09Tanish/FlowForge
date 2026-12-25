# Phase 2C.3: verification

Date: 2026-12-25. Milestone 2C.3 of [decision 0011](../decisions/0011-retries-and-terminal-failures.md): a list of failed runs, all attempts of a step, and reviews. Compared with
the accepted release `971d3c9`, which is `main` with [PR 14](https://github.com/09Tanish/FlowForge/pull/14).

> **Limit on independence.** The same AI session designed this, wrote the code and tested it. No other person or separate session has reviewed it.

> **It works for everybody who uses FlowForge**, also for runs that failed before. It doesn't need the [switch](../architecture/phase-2c-readiness.md#the-switch) for retries, which stays closed.

## In short

| | |
| --- | --- |
| **Built** | Migration `0006`. `GET /failures` with five filters, `GET /failures/{run_id}`, `PUT /failures/{run_id}/review`, `GET /runs/{id}/steps/{node_id}/attempts`. The page **Failures** with a page for each failure and a form for the review. |
| **Existing behaviour** | Nothing changes. The engine and the core weren't touched, no answer of the API lost or changed a field, and no existing table got a column. |
| **Goal for the speed** | The first page with 100,000 failed runs should take at most 50 ms. It takes **10 ms** in the middle and 15 for 99 %. One of 300 took 98, because of a pause of Python in the measuring process, which the real API doesn't have. [Benchmark](../benchmarks/phase-2c3.md) |
| **Protections broken on purpose** | @@BREAKS@@ |
| **Tests** | @@TESTS@@ |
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

@@BROKEN@@

## Findings on the way

| Finding | What was done |
| --- | --- |
| The filter for a frequent code with its reason took 230 ms | Statistics in the migration. A test fails without them. |
| A page with 20 different workflows of 10,000 steps each takes half a second, because the names of the steps are only in the workflows | [Known limit](../KNOWN_ISSUES.md). Unlikely, and nothing else waits meanwhile. |
| A browser test opened the list before its run had failed | The test was wrong and waits now. The page looks for new failures every 15 seconds. |
| Single requests of 100 ms in the benchmark | [Pauses of Python](../benchmarks/phase-2c3.md#the-list) in the measuring process. The real API has none, so nothing was changed. |

## The accepted release on the new tables

@@COMPAT@@

## Tests

@@TESTTABLE@@

## Checks

@@CHECKS@@

## Limits

- **Nobody knows who wrote a review.** There is no sign-in before Phase 5. For the same reason everybody who reaches the API can read and change all of them.
- **A review has no history.** The last change replaces the one before.
- **A failed run can't be continued yet.** A new run has to do everything again.
- Everything ran on one machine with 4 cores.

## What is missing for 2C.4

2C.4 is the [recovery run](../architecture/dead-letter-management.md#recovery-runs): migration `0007`, `POST /runs/{id}/recovery` with its confirmations, loading reused results in the engine, and the
button. Then the acceptance of 2C as a whole, and the decision about the switch. The rules exist in the core since 2C.1.

**Before it starts:** the owner's acceptance of 2C.3 and an approval of its own.
