# Phase 2C.5: verification

Date: 2026-12-26. A small corrective milestone: [decision 0012](../decisions/0012-fairness-after-an-outage.md), fairness between new runs and very many due retries. Compared with `main` at `380dd3d`, which
contains [PR 16](https://github.com/09Tanish/FlowForge/pull/16).

> **Waits for the owner's review.** Nothing is switched on: `API_RETRIES_ENABLED` is `false`, so nobody can create a workflow whose steps are tried again.

> **Limit on independence.** The same AI session designed this, wrote the code and tested it. No other person or separate session has reviewed it.

## In short

| | |
| --- | --- |
| **Built** | Option D of the decision: due retries of parked runs wait for a [place](../architecture/retry-scheduling.md#places) and share them with new runs, and the dispatcher sends retries and other steps [in turn](../architecture/dispatch-reconciliation.md#which-steps-first) |
| **Not changed** | The core, the API, the web interface, settings, tables. No migration. |
| **Goals of the decision** | **All PASS**: see [below](#the-goals). The crowd takes 2.3 % longer over five pairs, with 5 % allowed. One of the five was 8.8 % longer. |
| **Main result** | A small new run beside 10,000 due retries takes 0.6 s, and at most 1. Before, it was 35, and up to 68. |
| **Unfavourable** | In a storm of runs with several steps, a single retry can come much later than before, and a new run still takes 8 s: [benchmark](../benchmarks/phase-2c5.md#runs-with-several-steps) |
| **Protections broken on purpose** | @@BREAKS@@ |
| **Tests** | @@TOTAL@@ |

## The goals

| From the decision | Result |
| --- | --- |
| 1. Storm: a small new run takes at most 2 s for 99 %. All retries end at most 15 % later. | **PASS**: 0.95 and 0.84 s. They ended after 68.5 and 69.8 s instead of 70.3. |
| 2. Crowd: neither kind stops for longer than 15 s, and all runs take at most 5 % longer | **PASS**: 0.4 s at most. 2.3 % longer over five pairs: −2.9, +8.8, +3.6, +1.3, +1.3 %. |
| 3. A pass of the dispatcher takes at most 5 ms beside 100,000 parked runs, and a due step beside idle workers is ready within a second | **PASS**: 3.4 ms for 99 %, 4.1 at most. 530 ms for 99 %. |
| 4. Storms of runs with several steps | **PASS**, measured without a goal: [benchmark](../benchmarks/phase-2c5.md#runs-with-several-steps) |
| Runs with deadlines | **PASS**: `test_what_happens_to_a_run_without_a_place`, and with real processes in `test_new_runs_beside_many_due_retries` |
| A change of the orchestrator in the middle | **PASS**: it is killed in `test_new_runs_beside_many_due_retries`, while 300 retries are due and at most 20 runs may be active |

T-8, T-13 to T-15, T-20 and T-21 again, all with this code:

| | Tests | Result |
| --- | --- | --- |
| T-8 Two orchestrators wake the same step | `test_two_orchestrators_wake_the_same_steps`, `test_two_active_orchestrators_wake_each_step_once` | PASS |
| T-13 The orchestrator is killed or freezes | `test_the_orchestrator_is_killed_during_the_delay`, `…_while_it_wakes_steps`, `test_the_orchestrator_freezes_while_it_wakes_steps` | PASS |
| T-14 10,000 retries at the same moment | [Storm](../benchmarks/phase-2c5.md#storm): no attempt twice, 16 messages at most, no transaction over 100 ms. With 1,000: `test_many_steps_become_due_at_the_same_moment` | PASS |
| T-15 Four workers, 1,000 due retries | The same test | PASS |
| T-20 1,001 waiting runs | `test_waiting_runs_do_not_keep_others_from_starting`, `test_a_new_run_beside_1001_waiting_ones` | PASS |
| T-21 A retry in a run that is always in use | `test_a_retry_in_a_run_that_is_always_in_use` and the tests of its queue | PASS |

## Existing tests that changed

| Test | Change | Why |
| --- | --- | --- |
| `test_waiting_runs_do_not_keep_others_from_starting` | After waking, 4 runs aren't parked instead of 11: the 3 that the limit allows, and one that waits to start | It expected that woken runs pass the limit. This is what the decision changes. |
| `test_choosing_what_to_send_after_very_many_were_woken` | A limit of 2,000 active runs, and at most 5,000 compared rows instead of 2,000 | It needs 2,000 woken runs. Each run is looked at twice now, 4,040 rows. Without its protection it would be about 80,000, so the test still notices that. |

No other test was changed, except one import.

## Findings on the way

All of them are in the code of this milestone, and were corrected before it was finished.

| Finding | What was done |
| --- | --- |
| **Retries got far more than every other place.** The first version gave them half of the free places in every round, but only one new run starts in a round. A new test had shown it, and was loosened at first instead of the code. | The orchestrator counts how far one kind is ahead. The test expects exactly half again. |
| Places that parked runs got while nobody else was waiting counted as an advantage, so that later ones had to wait for it | Only what is shared counts: `test_nobody_saves_up_places` |
| Looking for retries among all ready steps took 83 ms in each pass with 40 large runs | Only the next step decides: `test_nobody_looks_for_retries_among_all_ready_steps` |
| Each pass looked through all active runs for a retry, also when there was none. The crowd took 155.5 s, about 10 % longer than before. | Retries are looked for only while there are some: `test_retries_are_looked_for_only_while_there_are_some` |
| The benchmark `waking` would wake only 1,000 of 10,000 runs now | It sets a higher limit for itself |

## Broken on purpose

@@BREAKLIST@@

## Tests

@@TESTS@@

## Checks

@@CHECKS@@

## Limits

- **Not between workflows or people.** Somebody who starts very many runs still makes others wait. That needs weights, and people who can sign in.
- **A few runs can pass the limit** of 1,000: those that others [use all the time](../architecture/retry-scheduling.md#places).
- The interface shows a due retry without a place as "waiting", with a time that has passed. It doesn't say why.
- Everything ran on one machine with 4 cores.
