# Phase 2C.2: verification

Date: 2026-12-25. Milestone 2C.2 of [decision 0011](../decisions/0011-retries-and-terminal-failures.md): failed steps are tried again after a delay, and runs can
have a deadline. Compared with the accepted release `513a948`, which is `main` with [PR 13](https://github.com/09Tanish/FlowForge/pull/13).

> **Limit on independence.** The same AI session designed this, wrote the code and tested it. No other person or separate session has reviewed it.

> **It is switched off.** `API_RETRIES_ENABLED` is `false`, so the API refuses workflows with a retry policy or a deadline, as before. All tests of retries open the
> switch for themselves only.

## In short

| | |
| --- | --- |
| **Built** | Migration `0005`. Saving failures and retries, waking, parked runs, deadlines. The registry knows which formats a worker reads. Handlers get the identity of their operation. API and web interface show what waits, and why a step gave up. The switch, closed. |
| **Without retries** | Nothing changes. As many steps per second as before: 0.3 % fewer to 5.1 % more in four loads, which is less than the scatter. |
| **Test plan** | T-1 to T-17, T-19 to T-23 and T-28 pass with real PostgreSQL and Redis, and with real processes where the [plan](../architecture/phase-2c-readiness.md#test-plan) says so |
| **Protections broken on purpose** | 82, one at a time. 69 were noticed at once, 10 after [a test was added or made stricter](#what-the-tests-didnt-notice-at-first), and 3 can't change anything. |
| **Tests** | 1,406 instead of 1,261. All earlier ones still exist. |
| **Goals for the speed** | All reached. One of 300 passes of the dispatcher took 5.7 ms instead of 5. [Benchmark](../benchmarks/phase-2c2.md) |
| **For the owner to decide** | After an outage of FlowForge with very many due retries, [new runs wait for all of them](#for-the-owner-to-decide). Not urgent while the switch is closed. |

## What was built

| Part | Where | Described in |
| --- | --- | --- |
| Migration `0005`: `retries` and `retry_at` of a step, `final_reason` of an attempt, `deadline_at`, `error_code` and `parked` of a run, the formats of a worker, two new and two changed indexes | `0005_retries.py`, `tables.py` | [Database](../architecture/retry-scheduling.md#database) |
| Saving a failure and what follows, waking, ending a run at its deadline | `save_failure`, `wake_runs`, `expire_run` in `packages/shared/flowforge_shared/runs.py` | [Transactions](../architecture/transaction-boundaries.md) |
| Looking for what is due, and queueing for busy runs | `orchestrator.py` | [Scheduling](../architecture/retry-scheduling.md) |
| The dispatcher and the limit of active runs leave parked runs out | `dispatcher.py`, `orchestrator.py` | [Parked runs](../architecture/retry-scheduling.md#parked-runs) |
| `gc.freeze()` at the start of the engine, so that Python doesn't stop it for 0.1 s now and then | `main.py` | [Loops](../architecture/execution-engine.md#loops) |
| `task.operation`, the same for every attempt | `handlers.py`, `worker.py` | [Four identities](../architecture/retry-policy.md#four-identities) |
| The switch, and the question whether a worker is too old | `config.py`, `workflows.py`, `runs.py` of the API | [The switch](../architecture/phase-2c-readiness.md#the-switch) |
| What people see: new fields in the [runs](../api/runs.md) and [operations](../api/operations.md) API, and in the web interface | `apps/api`, `apps/web` | |

**The core decides, and nothing else.** No rule about failures was added outside it. The only change in the core is the list `SCHEMA_VERSIONS`.

**No accepted decision was changed.** Five details are more exact than the design, or differ from it:

| Detail | Why |
| --- | --- |
| The query of the dispatcher asks for one ready step of each run (`LATERAL … LIMIT 1`) instead of whether one exists. The design said that the dispatcher doesn't change. | It chooses the same steps. The [measurement](../benchmarks/phase-2c2.md#ten-thousand-retries-at-the-same-moment) found that PostgreSQL needed 80 ms instead of 4 for it, right after very many steps became ready. |
| `ix_steps_ready` contains only ready steps that were sent, instead of all ready ones | The [same moment](../architecture/dispatch-reconciliation.md#cost): sometimes PostgreSQL used this index for the wrong purpose, and needed 44 ms instead of 3. |
| The search for due steps leaves out runs whose deadline has come | They are about to end. The design says that the deadline wins, and this way nobody has to wake them first. |
| Busy runs with due retries or deadlines use the loop and the connection of the recovery | So the sum of the connections stays the same |
| A deadline is searched without a lock first, and the run is locked after that | The design had `FOR UPDATE SKIP LOCKED` in the search itself. A busy run would have been invisible there, which was the reason of F-24. |

## Test plan

"Services" means real PostgreSQL and Redis, "processes" also real orchestrators and workers that are killed, frozen or cut off.

| | Covered by | Level | Result |
| --- | --- | --- | --- |
| T-1 Failure, then success | `test_a_temporary_failure_is_followed_by_a_success` | Services | PASS |
| T-2 Permanent failure | `test_a_permanent_failure_ends_the_run_in_spite_of_a_policy` | Services | PASS |
| T-3 Retries used up | `test_the_retries_are_used_up`. The list of failures is 2C.3. | Services | PASS |
| T-4 Crash during a retry | `test_a_worker_crashes_during_a_retry` | Processes | PASS |
| T-5 Lost again and again, in turn with failures | `test_workers_crash_again_and_again`, `test_lost_attempts_and_failures_have_limits_of_their_own`, `test_most_starts_of_a_step` | Processes, services | PASS |
| T-6 Unknown outcome | `test_nobody_knows_whether_there_was_an_effect`: the worker dies, the node hangs or breaks. One start, one effect. | Processes | PASS |
| T-7 The same failure twice | `test_the_same_failure_is_reported_twice`, `test_a_worker_dies_while_it_reports_a_failure` | Services, processes | PASS |
| T-8 Woken twice | `test_two_orchestrators_wake_the_same_steps`, `test_two_active_orchestrators_wake_each_step_once` | Services, processes | PASS |
| T-9 Late success while the step waits | `test_a_late_result_while_the_step_waits` | Services | PASS |
| T-10 Cancelled while waiting | `test_a_waiting_run_is_cancelled`, `test_a_run_is_cancelled_while_its_step_is_woken`, `test_a_waiting_run_is_cancelled_beside_a_working_engine` | Services, processes | PASS |
| T-11 Redis emptied during the delay | `test_redis_loses_everything_while_steps_wait` | Processes | PASS |
| T-12 PostgreSQL interrupted | `test_postgresql_is_away_while_a_failure_is_reported`, `test_a_failure_cannot_be_saved_in_time`, `test_the_orchestrator_loses_postgresql_while_steps_wait` | Processes | PASS |
| T-13 Orchestrator killed | `test_the_orchestrator_is_killed_during_the_delay`, `test_the_orchestrator_is_killed_while_it_wakes_steps`, `test_the_orchestrator_freezes_while_it_wakes_steps` | Processes | PASS |
| T-14 10,000 runs due at once | [Benchmark](../benchmarks/phase-2c2.md#ten-thousand-retries-at-the-same-moment), and `test_many_steps_become_due_at_the_same_moment` with 1,000 | Processes | PASS |
| T-15 Four workers compete for 1,000 retries | `test_many_steps_become_due_at_the_same_moment` | Processes | PASS |
| T-16 Format 1 | All earlier tests, and `test_format_1_is_saved_byte_for_byte_as_before` | All | PASS |
| T-17 Format 2 | `test_the_delays_of_a_policy`, `test_only_the_codes_of_a_policy`, `test_the_time_of_a_policy_is_over`, `test_a_policy_that_is_refused` and others | Services | PASS |
| T-19 Deadline | `test_the_deadline_passes` (waiting, ready, in progress, also with an unknown type of node), `test_a_deadline_passes_while_no_orchestrator_is_active`, `test_a_step_that_hangs_does_not_outlive_the_deadline` | Services | PASS |
| T-20 1,001 waiting runs | `test_waiting_runs_do_not_keep_others_from_starting`, `test_a_new_run_beside_1001_waiting_ones` | Services, processes | PASS |
| T-21 A retry in a run that is always in use | `test_a_retry_in_a_run_that_is_always_in_use` (1 and 8 workers), `test_a_deadline_in_a_run_that_is_always_in_use`, `test_due_work_queues_for_a_run_that_others_use`, `test_the_queue_for_due_work_has_a_limit` and three more | Processes, services | PASS |
| T-22 The switch and old workers | `test_a_closed_switch_refuses_format_2_and_saves_nothing`, `test_a_run_goes_on_after_the_switch_was_closed`, `test_an_old_worker_keeps_format_2_from_being_used` | Services | PASS |
| T-23 Undoing the migration | `test_undoing_the_retries_is_refused_if_something_would_be_lost`, `test_only_final_reasons_and_deadlines_are_lost_by_going_back` | Services | PASS |
| T-28 A node that hangs | `test_a_node_that_hangs_is_tried_again` | Processes | PASS |
| T-18, T-24, T-25 | Recovery runs are 2C.4 | | NOT RUN |
| T-26 Random runs | In the core since 2C.1. Here `test_random_runs`, with real tables. | Services | PASS |
| T-27 Broken protections | [Below](#broken-on-purpose) | All | PASS |

## Broken on purpose

**82 protections were broken one at a time**, 65 in Python and in the migration, and 17 in the web interface. Each time, the tests ran until one failed.

| | Python | Web |
| --- | --- | --- |
| Noticed at once | 53 | 16, three of them by TypeScript |
| Noticed only after a test was added or made stricter | 9 | 1 |
| Can't change anything | 3 | 0 |

| Protection | Broken in these ways |
| --- | --- |
| Saving a failure | No jitter. The delay counts from the wrong moment. The time for retries counts from the last attempt. Retries aren't counted. The reason is lost. A repeated report is decided again. |
| Parked runs | Never parked. Still parked after waking, and after the end. A wrong flag stays. They count for the limit of active runs. The dispatcher or the check after a start looks at them. |
| Waking | Never. Before the time. After the deadline. Without a second look under the lock. It waits for a locked run, or only skips it. A hundred in each round. Runs that were set aside aren't left out. The dispatcher isn't told. The step counts as sent already. |
| Queue for busy runs | No limit. Never longer. Given up after the first time. Nobody looks at it. Only a hundred steps of a run. |
| Deadline | Never. Not saved. Too early. Without a code. A busy run is skipped. A run that can't be ended blocks the others. After the retries of the same run. |
| Execution | Another identity for each attempt. Every failure is final. The worker reads only format 1. |
| Switch and old workers | Open by default. Not asked for drafts, when publishing, or for new runs. Also closes format 1. Old workers are ignored. Workers that have ended or disappeared count. The registry says the wrong formats. |
| Answers of the API | Without the time of the next attempt. Without the reason. The wrong number of retries. Waiting and ready steps, or parked and active runs, aren't told apart. |
| Migration | The way back is never refused. It overlooks drafts, versions, waiting steps, attempts, or new codes. Nobody is locked out while it looks. Old workers seem to read format 2. A step can wait without a time. A parked run can end. |
| Dispatcher | All ready steps in the small index. All ready steps of a run are read. Whoever waits longest doesn't come first. |
| Web interface | Without the time, the reason, the deadline or the code. Unknown reasons and codes disappear. New events have no words. Waiting steps aren't counted, or are called something else. New answers are refused, or accepted without the new fields. |

### What the tests didn't notice at first

**The code was right each time, but nothing would have shown a later mistake.** Each has a test now, and the breakage was tried again.

| Breakage | Why nobody noticed |
| --- | --- |
| No jitter | The tolerance of the test was so fine that it could never fail |
| The dispatcher isn't told about woken steps | An earlier step of the test had told it already |
| A woken step counts as sent already, so it is sent later | The step in the test had never been sent |
| Waiting steps are counted as ready ones | The test had exactly one of each |
| The final reason is missing in the answer | It was only read from the table |
| Steps of a run beyond its deadline are looked for | They took no places of other runs in any test |
| Undoing the migration overlooks a final failure with a new code | Another case covered it by chance. PostgreSQL would have refused too, but without an explanation. |
| Undoing the migration doesn't wait for somebody who saves | No test had two connections there |
| The longest waiting runs don't come first, if there are more than the dispatcher looks at | Untested since 2B |
| Web: a code of a failed run that the interface doesn't know | Only known ones were shown |

### The three that can't change anything

| Breakage | Why |
| --- | --- |
| Steps aren't compared with the time again under the lock | The core compares them too. If **both** are taken out, a test fails. |
| The core gets a wrong time and no deadline while it wakes | The same from the other side. The queries have already left out steps that aren't due and runs beyond their deadline, with the time of the same transaction. |
| After a run was ended by its deadline, its retries are looked for | None is waiting any more, because ending the run has cancelled them. It costs one search. |

**The tests of processes were also made independent of the speed of the machine.** Four needed several steps to wait at the same moment with a delay of about a second. That failed once
beside two other test runs.

## Findings on the way

| Finding | What was done |
| --- | --- |
| After very many steps became ready at once, the dispatcher needed 80 ms for a pass instead of 4 | Corrected in its query. The cause existed since 2A, but only waking makes so many steps ready at once. |
| The same in another way, and only sometimes: a plan that PostgreSQL made while a few hundred steps were ready read all of them for each run, 44 ms instead of 3 | Corrected in migration `0005`: the index that led to it is smaller now. One test covers both and fails without either correction. |
| The rest of the transactions longer than 100 ms began or ended together with a complete garbage collection of Python in the same process, which takes 60 to 130 ms | One line at the start of the engine. A test fails without it. It has been like that since Phase 1. |
| A design detail would have hidden deadlines of busy runs, like F-24 did with lost attempts | Built differently from the start: see [above](#what-was-built) |
| The coverage showed that no test ever waited too long for a busy run with a due retry or deadline | Seven tests added that go through it step by step. The code was right. |
| A handler can't pass on when a service wants to be asked again (`Retry-After`), although the core accepts it | [Recorded](../TECHNICAL_DEBT.md#planned-improvements). The first connector in Phase 4 needs it. |
| `GET /operations` counts waiting steps, and takes 50 ms beside 100,000 | Recorded. Metrics are milestone 2D. |
| New runs wait for all others after very many retries became due at once | [For the owner to decide](#for-the-owner-to-decide) |

## Old and new releases together

An update never replaces everything at once, so both releases have to work on the new tables together.

| Check | Result |
| --- | --- |
| The code and the tests of the accepted release `513a948`, with migration `0005` added: 313 of its integration tests | 308 pass. The other 5 fail as they have to: four compare the tables with migration `0004`, and one uses `waiting` as a state that the tables don't know. |
| Old workers with a new orchestrator, a new worker with an old orchestrator, and an old and a new worker together. 260 steps each, and one worker is killed. | Every run succeeds, every step has one accepted result, and lost attempts are recovered in both directions |
| An old worker and a run of format 2, which the switch prevents normally | It logs an error, leaves the run alone and goes on with others. A new worker finishes the run. |
| While an old worker is running, format 2 is used | Refused with `409 workers_outdated`: `test_an_old_worker_keeps_format_2_from_being_used` |
| Going back, after the switch was open and something was made with it | Refused, and nothing is changed: T-23 |

The second and third check used real processes of both releases on one database. That needs two checkouts, so it isn't part of CI. The old tests of containers and
of runs that are always in use weren't repeated on the new tables.

## Tests

| | Before | Now | Result |
| --- | --- | --- | --- |
| Core | 660 | 660 | All pass |
| Shared, engine and API without services | 187 | 188 | All pass |
| Integration with PostgreSQL and Redis | 358 | 498 | All pass, in eight parts: 62, 68, 47, 195, 6, 6, 33 and 81 |
| Web | 39 | 42 | All pass |
| End-to-end in a browser | 17 | 18 | All pass |
| **Together** | **1,261** | **1,406** | |

**All earlier tests still exist.** Two of them have another example now, because they used `waiting` and a new code as something that the tables refuse. A few others
expect more fields in an answer or a row: the final reason, and the numbers of parked runs and waiting steps. The list of what the tables may lag behind the core got shorter. No
expectation was weakened.

**Coverage by the integration tests alone**, lines and branches separately. Processes that a test kills can't report theirs.

| | Lines | Branches |
| --- | --- | --- |
| API | 92.6 % | 86.0 % |
| Shared package | 97.8 % | 90.0 % |
| of it `runs.py`, which saves every decision | 99.6 % (242 of 243) | 97.5 % (78 of 80) |
| Engine | 95.8 % | 89.2 % |
| of it `orchestrator.py`, which wakes and ends | 99.6 % (232 of 233) | 96.4 % (54 of 56) |
| of it `worker.py` | 97.2 % (314 of 323) | 97.1 % (66 of 68) |

The line that is missing in the orchestrator passes on an unexpected error of the database. Another one was missing at first: it refuses to repeat a node that this release can't
execute. It exists since 2B, and has a test now. The core has tests of its own, which didn't change: 99.8 % of the lines and 99.5 % of the branches in 2C.1.

## Checks

The code of the product was the same in all of them. After the measurements, only one more test was added.

| Check | Result |
| --- | --- |
| Ruff, format and mypy (strict, 131 files), from a fresh checkout | PASS |
| 848 tests without services, from a fresh checkout | PASS |
| 498 integration tests with PostgreSQL 17.12 and Redis 8.12.2, among them those of Redis delivery, distributed workers and F-24 | PASS |
| ESLint, Prettier, TypeScript and 42 tests of the web interface, from a fresh checkout | PASS |
| Compose from a fresh checkout, with four workers: all services healthy | PASS |
| 18 end-to-end tests in a browser against that stack | PASS |
| That stack, with its default settings, refuses format 2 with `unsupported_schema_version`, and `limits` in format 1 | PASS |
| Seven [demonstrations](../demonstrations/phase-2c2.md) with an open switch and killed processes | PASS |
| [Benchmark](../benchmarks/phase-2c2.md), with the accepted release for comparison | PASS, with one pass of the dispatcher of 5.7 ms |
| 82 breakages | PASS, 79 noticed and three explained |
| The accepted release on the new tables, and both releases together | PASS |
| Links between the documents | PASS |
| CI for this branch | See [PR 14](https://github.com/09Tanish/FlowForge/pull/14) |
| T-18, T-24 and T-25, the list of failures, reviews and recovery runs | NOT RUN: they belong to 2C.3 and 2C.4 |
| The demonstrations of earlier phases on this machine | NOT RUN: CI repeats them for every change |
| A real service outside, several machines, Windows and Docker Desktop | NOT RUN: none is available |
| Anything BLOCKED | Nothing |

## Limits

- **No real service was called.** The nodes of the tests and of the demonstration fail as they are told. Connectors come in Phase 4.
- **A stable operation proves nothing.** It lets a service recognise a repetition, if the service can do that. FlowForge never promises that something outside happened exactly
  once.
- **A retry trusts the contract of its node.** If a node says that nothing has happened and that is wrong, the effect is repeated.
- **Everything ran on one machine** with 4 cores. Overload is part of the measurements, several machines aren't.
- **The tests change the time in PostgreSQL instead of waiting for hours.** Delays of seconds are waited for in the tests with processes and in the demonstration.

## For the owner to decide

**After an outage of FlowForge, new runs wait for all due retries.** With 10,000 runs that were woken together, a small new run took 32 seconds in the middle, and up to 64
([measured](../benchmarks/phase-2c2.md#ten-thousand-retries-at-the-same-moment)).

This is how the accepted design works: [each run gets one turn](../architecture/retry-scheduling.md#storms-and-fairness) before any gets a second, and new runs start when fewer
than 1,000 are in progress. Woken runs count, so after 10,000 were woken nothing new starts for a while.

| Possibility | Result |
| --- | --- |
| **Leave it for now** (recommended) | Nothing changes. It needs an outage with thousands of due retries, and the switch is closed. |
| Wake only as many runs as the limit allows, and keep some places for new runs | New runs start soon, and the last retries come as late as today. A change of the accepted design, best before the switch is opened in 2C.4. |

## What is missing for 2C.3

2C.3 is the [list of failures](../architecture/dead-letter-management.md) with its reviews. It needs migration `0006` with the table `run_reviews` and the indexes for failed
runs and attempts, `GET /failures`, an endpoint for the attempts of a step, and a page. **Everything that it shows is saved already:** the code, the message and the final
reason of each attempt, the number of retries, and the code of a missed deadline.

**Before it starts:** the owner's acceptance of 2C.2 and an approval of its own.
