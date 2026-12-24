# Failure matrix of the delivery

Every row is an automated test with a real PostgreSQL and a real, disposable Redis that keeps nothing after a restart. Connections go
through a gate that can close, freeze, or lose answers. Unless another file is named, the tests are in
`tests/integration/test_delivery_failures.py`. They use one process with both roles, or several. What happens when separate workers and orchestrators
disappear is in [distributed recovery](distributed-recovery.md).

| | Failure | What happens | Test |
| --- | --- | --- | --- |
| A | PostgreSQL has committed, sending fails | The step stays ready and unsent. It is sent when Redis is back. | `test_a_redis_fails_before_anything_is_sent` |
| B | Sent, but `dispatched_at` can't be saved | Sent again. The copy is refused. | `test_b_the_time_of_sending_cannot_be_saved` |
| C | Redis has the message, its answer is lost | Not recorded, so sent again. The copies are refused. | `test_c_the_answer_of_redis_is_lost` |
| D | The same message 101 times, three engines | One claim, one execution | `test_d_the_same_message_many_times`, `test_d_two_copies_at_the_same_moment` |
| E | An old message after a newer attempt | Refused as `outdated`. Nothing is written. | `test_e_an_old_message_after_a_newer_attempt` |
| F | A message after the run was cancelled | Refused as `run_not_running` | `test_f_the_run_is_cancelled_while_the_message_waits` |
| G | The worker dies before its claim is committed | Another one takes the message over. Attempt 1. | `test_ghi_the_engine_dies[g]`, `test_g_another_worker_takes_a_message_over` |
| H | It dies after the commit, before acknowledging | The message comes again and is refused. The lease ends attempt 1, attempt 2 follows. | `test_ghi_the_engine_dies[h]` |
| I | It dies after acknowledging, before executing | The lease ends attempt 1, attempt 2 follows | `test_ghi_the_engine_dies[i]` |
| J | Redis loses everything, repeatedly: emptied, restarted, stream deleted, entries removed | Sent again from PostgreSQL. No attempt is repeated. | `test_j_redis_loses_every_message`, `test_j_after_a_loss_nobody_waits_for_the_reconciliation`, `test_j_a_loss_is_noticed_while_there_is_something_to_send` |
| K | Redis freezes | The step in progress ends and is saved, new runs are accepted and started. The rest continues afterwards. No transaction stays open. | `test_k_redis_freezes` |
| L | PostgreSQL is away while messages wait | Not acknowledged, not executed. Continues afterwards with the same message. | `test_l_postgres_is_away_while_messages_wait`, `test_l_postgres_goes_away_when_the_worker_has_the_message` |
| L | PostgreSQL saves the claim, its answer is lost | Not executed on suspicion. The lease ends the attempt, the next one is executed once. | `test_l_nobody_knows_whether_the_claim_was_saved` |
| M | Both away, Redis empty, back in either order | All runs succeed, one accepted result for each step | `test_m_both_come_back_one_after_the_other` |
| N | Nine kinds of invalid messages between valid ones | Removed and counted. Their contents appear in no log. | `test_n_invalid_messages_between_valid_ones` |
| O | The consumer group is removed, five times | Created again. Nothing is lost. | `test_o_the_consumer_group_disappears`, `test_o_waiting_messages_survive_the_loss_of_the_group` |
| P | Stopping during a blocking read | Ends in less than 0.4 seconds, with a frozen Redis in 1.3. Unclaimed messages are given back. | `test_p_stopping_during_a_blocking_read`, `test_p_a_stopping_engine_gives_messages_back` |

## Rules that hold in every case

`Runs.finish()` in `tests/integration/engines.py` checks each run at its end. It sends the saved events to the core again, which
has to arrive at exactly the saved state, and compares events, attempts and outputs.

| Rule | Checked by |
| --- | --- |
| No accepted result disappears, no ended run opens again | `Runs.finish()` |
| No second open attempt, no old attempt replaces a result | `Runs.finish()`, index `uq_step_attempts_open`, E |
| No handler begins before its claim is saved | G, H, I and L count executions |
| No branch that wasn't chosen is executed | J and M use a condition, and look at both sides |
| No cancelled step starts | F, `test_cancelling_while_steps_are_sent_and_claimed` |
| No ready step is stranded | Every run in every test has to end |
| Nothing with outside effects is repeated by itself | `test_a_step_with_outside_effects_is_not_repeated` in `test_engine_recovery.py`, which runs through Redis now |
| Late bookkeeping can't touch a newer attempt | `test_late_bookkeeping_cannot_touch_a_newer_attempt` in `test_delivery_backpressure.py` |

## Would the tests notice?

29 protections were broken on purpose, one at a time, such as acknowledging before the claim, creating the stream while sending, or executing after an
uncertain commit. **27 breakages make a test fail.** The first round found seven gaps in the tests, which were closed. The other two change
nothing, because a second protection does the same: the attempt number is compared before and after waiting for the lock, and extra
fields are refused by two checks.

## The connection itself

F-17 is covered by `packages/shared/tests/test_redis.py` and `tests/integration/test_delivery_connection.py`: Redis away, silent, stopped during
a command, back again, a wrong password, blocking reads, interrupted reads, repeated failures without using up the pool, and closing during a
command.
