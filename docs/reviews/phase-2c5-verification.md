# Phase 2C.5: verification

Date: 2026-12-26. A small corrective milestone: [decision 0012](../decisions/0012-fairness-after-an-outage.md), fairness between new runs and very many due retries. Compared with `main` at `380dd3d`, which
contains [PR 16](https://github.com/09Tanish/FlowForge/pull/16).

> **Accepted by the owner on 2026-12-26.** Nothing is switched on: `API_RETRIES_ENABLED` is `false`, so nobody can create a workflow whose steps are tried again.

> **Limit on independence.** The same AI session designed this, wrote the code and tested it. No other person or separate session has reviewed it.

## In short

| | |
| --- | --- |
| **Built** | Option D of the decision: due retries of parked runs wait for a [place](../architecture/retry-scheduling.md#places) and share them with new runs, and the dispatcher sends retries and other steps [in turn](../architecture/dispatch-reconciliation.md#which-steps-first) |
| **Not changed** | The core, the API, the web interface, settings, tables. No migration. |
| **Goals of the decision** | **All PASS**: see [below](#the-goals). The crowd takes 1.6 % longer over six pairs, with 5 % allowed. One of the six was 8.8 % longer. |
| **Main result** | A small new run beside 10,000 due retries takes 0.6 s, and at most 1. Before, it was 35, and up to 68. |
| **Unfavourable** | In a storm of runs with several steps, a single retry can come much later than before, and a new run still takes 7 to 8 s: [benchmark](../benchmarks/phase-2c5.md#runs-with-several-steps) |
| **Protections broken on purpose** | 42, one at a time. All are noticed, 8 of them only after [tests were added](#broken-on-purpose). |
| **Tests** | **1,591** instead of 1,568. All pass. |

## The goals

| From the decision | Result |
| --- | --- |
| 1. Storm: a small new run takes at most 2 s for 99 %. All retries end at most 15 % later. | **PASS**: 0.95, 0.84 and 0.99 s. They ended after 68.5, 69.8 and 71.1 s instead of 70.3. |
| 2. Crowd: neither kind stops for longer than 15 s, and all runs take at most 5 % longer | **PASS**: 0.4 s at most. 1.6 % longer over six pairs: −2.9, +8.8, +3.6, +1.3, +1.3, −1.5 %. |
| 3. A pass of the dispatcher takes at most 5 ms beside 100,000 parked runs, and a due step beside idle workers is ready within a second | **PASS**: 2.9 ms for 99 %, 3.4 at most. 525 ms for 99 %. |
| 4. Storms of runs with several steps | **PASS**, measured without a goal: [benchmark](../benchmarks/phase-2c5.md#runs-with-several-steps) |
| Runs with deadlines | **PASS**: `test_what_happens_to_a_run_without_a_place`, and with real processes in `test_new_runs_beside_many_due_retries` |
| A change of the orchestrator in the middle | **PASS**: it is killed in `test_new_runs_beside_many_due_retries`, while 300 retries are due and at most 20 runs may be active |

T-8, T-13 to T-15, T-20 and T-21 again, all with this code:

| | Tests | Result |
| --- | --- | --- |
| T-8 Two orchestrators wake the same step | `test_two_orchestrators_wake_the_same_steps`, `test_two_active_orchestrators_wake_each_step_once` | PASS |
| T-13 The orchestrator is killed or freezes | `test_the_orchestrator_is_killed_during_the_delay`, `…_while_it_wakes_steps`, `test_the_orchestrator_freezes_while_it_wakes_steps` | PASS |
| T-14 10,000 retries at the same moment | [Storm](../benchmarks/phase-2c5.md#storm): no attempt twice, 18 messages at most, no transaction over 100 ms. With 1,000: `test_many_steps_become_due_at_the_same_moment` | PASS |
| T-15 Four workers, 1,000 due retries | The same test | PASS |
| T-20 1,001 waiting runs | `test_waiting_runs_do_not_keep_others_from_starting`, `test_a_new_run_beside_1001_waiting_ones` | PASS |
| T-21 A retry in a run that is always in use | `test_a_retry_in_a_run_that_is_always_in_use` and the tests of its queue | PASS |

## Existing tests that changed

| Test | Change | Why |
| --- | --- | --- |
| `test_waiting_runs_do_not_keep_others_from_starting` | After waking, 4 runs aren't parked instead of 11: the 3 that the limit allows, and one that waits to start | It expected that woken runs pass the limit. This is what the decision changes. |
| `test_choosing_what_to_send_after_very_many_were_woken` | A limit of 2,000 active runs. It checks both queries now: the simple one with its old limit of 2,000 compared rows, the one with turns with 5,000. | It needs 2,000 woken runs. With turns, each run is looked at twice: 4,040 rows. Without the protection it would be about 80,000, so the test still notices that. |
| `test_what_is_shown_of_a_waiting_step`, `test_a_run_is_parked_only_while_nothing_else_can_be_done` | A fixed delay instead of a random one | Changed after the acceptance. They need a step that still waits. The random delay can be a few milliseconds, and then they fail, as the first one did in CI. They check the same as before. |

No other existing test was changed.

## Findings on the way

All of them are in the code of this milestone, and were corrected before it was finished.

| Finding | What was done |
| --- | --- |
| **Retries got far more than every other place.** The first version gave them half of the free places in every round, but only one new run starts in a round. A new test had shown it, and was loosened at first instead of the code. | The orchestrator counts how far one kind is ahead. The test expects exactly half again. |
| Places that parked runs got while nobody else was waiting counted as an advantage, so that later ones had to wait for it | Only what is shared counts: `test_nobody_saves_up_places` |
| Looking for retries among all ready steps took 83 ms in each pass with 40 large runs | Only the next step decides: `test_nobody_looks_for_retries_among_all_ready_steps` |
| Each pass looked through all active runs for a retry, also when there was none. The crowd took 155.5 s, about 10 % longer than before. | Retries are looked for only while there are some: `test_retries_are_looked_for_only_while_there_are_some` |
| **Also without a retry, a step cost PostgreSQL 4 % more CPU time**, and one load was 5 to 6 % slower. Nobody uses retries today, so everybody would have paid. | The dispatcher uses [the simple query](../benchmarks/phase-2c5.md#without-retries) unless there are retries |
| The benchmark `waking` would wake only 1,000 of 10,000 runs now | It sets a higher limit for itself |

## Broken on purpose

42 changes, one at a time, in copies of the repository: 23 of the places and 19 of the turns. Among them: no limit, one place more or less, everything for one kind, half in each round, forgotten or wrong
counting, the wrong kind first, nothing remembered, and forgetting after a failed search that there are retries.

- **All 42 are noticed.** At first, 8 weren't: what the balance of places counts and when it starts again (2), what the second search takes and how often (4), going on without a free place, and which step
  decides about the kind of a run. Two of the new tests had a wrong set-up themselves, which showed because a breakage still went unnoticed or the correct code failed.
- Two breakages were only invalid SQL in the first round. They were repeated with valid ones.
- The breakages of the turns were all repeated with the final code. Those of the places concern code that hasn't changed since.

## Tests

| | Before | Now | Result |
| --- | --- | --- | --- |
| Without services: core, shared, engine, API | 848 | 848 | All pass |
| Integration with PostgreSQL and Redis | 609 | 632 | All pass, in eight parts: 62, 68, 47, 302, 6, 6, 33 and 108 |
| Web | 83 | 83 | All pass |
| End-to-end in a browser | 28 | 28 | All pass: 23 with the switch closed, 5 with it open |
| **Together** | **1,568** | **1,591** | |

In the first complete run, one test failed: the new one with a deadline read a field of the API under a wrong name. It was corrected, and all ran again with the final code.

**Coverage of the engine by the integration tests alone:** lines 96.4 % (before 96.0), branches 91.4 % (before 89.9). The shared package has 98.0 and 90.2 %, as before.

## Checks

| Check | Result |
| --- | --- |
| Ruff, format and mypy (strict, 141 files), from a fresh checkout | PASS |
| 848 tests without services, from a fresh checkout | PASS |
| 632 integration tests with PostgreSQL 17.12 and Redis 8.12.2 | PASS |
| ESLint, Prettier, TypeScript and 83 tests of the web interface, from a fresh checkout | PASS |
| Docker builds and Compose from a fresh checkout, with four workers: all services healthy | PASS |
| 28 end-to-end tests in a browser against that stack | PASS |
| [Goals of decision 0012](#the-goals) | PASS |
| [Goals of 2C](../benchmarks/phase-2c5.md#what-else-could-have-become-slower) that this could change | PASS |
| 42 breakages | PASS |
| T-8, T-13 to T-15, T-20, T-21 | PASS |
| Links between the documents | PASS |
| CI for this branch | See [PR 17](https://github.com/09Tanish/FlowForge/pull/17) |
| Demonstrations of earlier phases, the update from 2B | NOT RUN here. CI repeats the demonstrations. The update isn't affected: tables and messages are the same. |
| Several machines, other browsers than Chromium, Windows and Docker Desktop | NOT RUN: none is available |
| Anything BLOCKED | Nothing |

## Limits

- **Not between workflows or people.** Somebody who starts very many runs still makes others wait. That needs weights, and people who can sign in.
- **A few runs can pass the limit** of 1,000: those that others [use all the time](../architecture/retry-scheduling.md#places).
- The interface shows a due retry without a place as "waiting", with a time that has passed. It doesn't say why.
- Everything ran on one machine with 4 cores.
