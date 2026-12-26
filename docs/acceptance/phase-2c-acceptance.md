# Phase 2C acceptance

**Status: accepted by the owner on 2026-12-26, as built and switched off.** Milestones 2C.1, 2C.2 and 2C.3 were accepted before. This record is about 2C.4 and 2C as a whole. It was written on 2026-12-25 in [PR 16](https://github.com/09Tanish/FlowForge/pull/16), so it can't
contain its own commit or its CI run.

> **Limit on independence.** The same AI session designed, wrote and tested all of 2C. No other person or separate session has reviewed it.

## What the owner was asked

| Question | Recommendation | Decision |
| --- | --- | --- |
| Is 2C.4 accepted, with its [additions](../reviews/phase-2c4-verification.md#what-is-more-than-the-design)? | **Yes** | **Accepted** |
| Is 2C accepted as a whole? | **Yes, as built and switched off** | **Accepted** |
| Is [decision 0012](../decisions/0012-fairness-after-an-outage.md) accepted, and built as 2C.5 before 2D? | **Yes** | Open |
| Is the switch `API_RETRIES_ENABLED` opened? | **Not yet.** After 2C.5, and with a tested backup. No built-in node has temporary failures, so before the connectors of Phase 4 only recovery runs would gain from it. | Not opened |

## What was required and what exists

| Requirement | State | Evidence |
| --- | --- | --- |
| Policies, classification and format 2 | Accepted | [2C.1](../reviews/phase-2c1-verification.md) |
| Waiting, waking, deadlines, limits for lost attempts | Accepted | [2C.2](../reviews/phase-2c2-verification.md) |
| List of failures and reviews | Accepted | [2C.3](../reviews/phase-2c3-verification.md) |
| Recovery runs, with confirmations | Accepted | [2C.4](../reviews/phase-2c4-verification.md), [ten demonstrations](../demonstrations/phase-2c4.md) |
| Format 1 behaves as before | PASS | T-16, and 2B's own data in the [update](../reviews/phase-2c4-verification.md#the-update-from-2b) |
| Way back, as long as nothing new was used | PASS | [Update](../reviews/phase-2c4-verification.md#the-update-from-2b), section 5 |
| Backup and restoration | PASS, with throwaway data | [Update](../reviews/phase-2c4-verification.md#the-update-from-2b), section 9 |
| Off by default | PASS | T-22, `.env.example`, `docker-compose.yml` |

## T-1 to T-28

All of them ran again on 2026-12-25 with the code of this branch, with real PostgreSQL and Redis. The scenarios are described in the [plan](../architecture/phase-2c-readiness.md#test-plan). A number
in brackets says how many cases a test has.

| | Scenario | Evidence | Result |
| --- | --- | --- | --- |
| T-1 | A temporary failure, then success | `test_a_temporary_failure_is_followed_by_a_success` | PASS |
| T-2 | Permanent failure in spite of a policy | `test_a_permanent_failure_ends_the_run_in_spite_of_a_policy` | PASS |
| T-3 | Retries used up | [2C.3](../demonstrations/phase-2c3.md): `test_the_retries_are_used_up`, `test_failures_show_what_is_possible_and_what_was_done` | PASS |
| T-4 | Crash during a retry | `test_a_worker_crashes_during_a_retry` | PASS |
| T-5 | Lost again and again | `test_workers_crash_again_and_again`, `test_lost_attempts_and_failures_have_limits_of_their_own`, `test_most_starts_of_a_step` | PASS |
| T-6 | Unknown outcome outside | `test_nobody_knows_whether_there_was_an_effect` (3) | PASS |
| T-7 | The same failure twice | `test_the_same_failure_is_reported_twice`, `test_a_worker_dies_while_it_reports_a_failure` (2) | PASS |
| T-8 | Two orchestrators wake the same step | `test_two_orchestrators_wake_the_same_steps`, `test_two_active_orchestrators_wake_each_step_once` | PASS |
| T-9 | Late success while the step waits | `test_a_late_result_while_the_step_waits` | PASS |
| T-10 | Cancelled while waiting | `test_a_waiting_run_is_cancelled`, `test_a_run_is_cancelled_while_its_step_is_woken` (5), `test_a_waiting_run_is_cancelled_beside_a_working_engine` | PASS |
| T-11 | Redis is emptied during the delay | `test_redis_loses_everything_while_steps_wait` | PASS |
| T-12 | PostgreSQL is interrupted | `test_postgresql_is_away_while_a_failure_is_reported`, `test_a_failure_cannot_be_saved_in_time`, `test_the_orchestrator_loses_postgresql_while_steps_wait` | PASS |
| T-13 | The orchestrator is killed | `test_the_orchestrator_is_killed_during_the_delay`, `test_the_orchestrator_is_killed_while_it_wakes_steps`, `test_the_orchestrator_freezes_while_it_wakes_steps` | PASS |
| T-14 | 10,000 retries at the same moment | [Benchmark](../benchmarks/phase-2c4.md#the-benchmarks-of-2c-once-more) with 10,000 runs, and with 1,000: `test_many_steps_become_due_at_the_same_moment` | PASS |
| T-15 | Four workers, 1,000 due retries | `test_many_steps_become_due_at_the_same_moment` | PASS |
| T-16 | Format 1 behaves as before | All tests of earlier milestones, [demonstration I](../demonstrations/phase-2c4.md#i-a-workflow-in-format-1), and `test_format_1_is_saved_byte_for_byte_as_before` (4), `test_format_1_can_be_continued` | PASS |
| T-17 | Format 2 and its policies | `test_the_delays_of_a_policy` (6), `test_only_the_codes_of_a_policy` (2), `test_the_time_of_a_policy_is_over`, `test_a_policy_that_is_refused` (21) | PASS |
| T-18 | Recovery after confirmed effects | Demonstrations [A](../demonstrations/phase-2c4.md#a-three-steps-succeeded-and-the-fourth-one-failed), [F](../demonstrations/phase-2c4.md#f-the-first-recovery-fails-as-well), `recovery.spec.ts` in a browser, and `test_only_what_did_not_succeed_is_executed`, `test_a_chain_always_leads_to_the_run_with_the_result`, `test_a_worker_crashes_during_a_recovery_run` | PASS |
| T-19 | The deadline passes | `test_the_deadline_passes` (6), `test_a_deadline_passes_while_no_orchestrator_is_active`, `test_a_step_that_hangs_does_not_outlive_the_deadline`, `test_a_deadline_begins_anew` | PASS |
| T-20 | 1,001 waiting runs | `test_waiting_runs_do_not_keep_others_from_starting`, `test_a_new_run_beside_1001_waiting_ones` | PASS |
| T-21 | A retry in a run that is always in use | `test_a_retry_in_a_run_that_is_always_in_use` (2), `test_a_deadline_in_a_run_that_is_always_in_use`, `test_due_work_queues_for_a_run_that_others_use` (2), `test_the_queue_for_due_work_has_a_limit` (2) | PASS |
| T-22 | Closed switch, old workers | [Update](../reviews/phase-2c4-verification.md#the-update-from-2b), sections 4 and 6, and `test_a_closed_switch_refuses_format_2_and_saves_nothing`, `test_a_run_goes_on_after_the_switch_was_closed`, `test_an_old_worker_keeps_format_2_from_being_used`, `test_an_obstacle` (4), `test_an_engine_that_does_not_know_recovery_runs` | PASS |
| T-23 | Undoing the migrations | [Update](../reviews/phase-2c4-verification.md#the-update-from-2b), sections 5 and 8, and `test_undoing_the_retries_is_refused_if_something_would_be_lost` (4), `test_undoing_the_retries_waits_for_those_who_save`, `test_undoing_the_reviews_waits_and_is_refused`, `test_undoing_the_recovery_runs_waits_and_is_refused`, `test_only_final_reasons_and_deadlines_are_lost_by_going_back` | PASS |
| T-24 | Two people recover at the same time | [Demonstration E](../demonstrations/phase-2c4.md#e-twenty-requests-at-the-same-time), and `test_many_requests_create_one_run` (3), `test_one_request_waits_for_another_one` | PASS |
| T-25 | Recovery without the needed confirmation | [Demonstration D](../demonstrations/phase-2c4.md#d-nobody-knows-whether-the-customer-was-charged), and `test_an_unknown_effect_has_to_be_confirmed`, `test_a_step_that_was_interrupted` (2), `test_a_doubt_is_asked_about_only_once` | PASS |
| T-26 | Random runs | `test_the_rules_hold_in_every_run`, `test_random_runs_reach_every_situation` in the core, and `test_random_runs` (6), `test_random_workflows` (12) | PASS |
| T-27 | Every protection is broken on purpose | [2C.4](../reviews/phase-2c4-verification.md#broken-on-purpose): 93, of which 92 are noticed and one can't change any result. Those of [2C.1](../reviews/phase-2c1-verification.md), [2C.2](../reviews/phase-2c2-verification.md#broken-on-purpose) and [2C.3](../reviews/phase-2c3-verification.md#broken-on-purpose) weren't repeated. | PASS |
| T-28 | A node that hangs | `test_a_node_that_hangs_is_tried_again` | PASS |

## Goals for the speed

All were measured again: [benchmark](../benchmarks/phase-2c4.md#the-benchmarks-of-2c-once-more).

| Goal | Result |
| --- | --- |
| Nine goals for waiting steps, waking, the dispatcher, cancelling, failures and idle processes | PASS. A single one of 300 requests for the first page of failures took 95 ms instead of 50. |
| At most 5 % fewer steps per second than 2B | **PASS over all twelve rounds, 1.6 to 4.2 % fewer. FAIL in the first of three series, 5 to 13 % fewer.** |
| Small new runs beside 10,000 due retries | No goal. **30 seconds in the middle, up to a minute.** [Decision 0012](../decisions/0012-fairness-after-an-outage.md) |
| Continuing a run | No goal. 21 ms with 10 steps, **0.8 s with 10,000, in one transaction** |

## What is guaranteed

- A step has one accepted outcome in its run, and a reused step is never executed again.
- A run that has ended never changes. It is continued by at most one other run, however many people ask at once.
- What may have happened outside is only repeated if its node is declared harmless to repeat, or if a person confirmed exactly this step.
- Waiting, deadlines and links are in PostgreSQL. They survive the loss of Redis and of every process.

**Not guaranteed:** that something outside happens exactly once. That the reused data is still current. That a run can be continued if its missing result can't be produced again.

## What stays open

- [Decision 0012](../decisions/0012-fairness-after-an-outage.md): very many retries at once make new runs wait.
- [Technical debt](../TECHNICAL_DEBT.md) and [known issues](../KNOWN_ISSUES.md). None is about the correctness of execution.
- The policy for retention, sensitive data and credentials, before several people use FlowForge.

## Ready for 2D?

**Yes, technically.** 2D, metrics and dashboards, needs nothing that is missing. The recommendation is to build 2C.5 first, so that the dashboards show an order that stays. 2D needs an approval of its own.
