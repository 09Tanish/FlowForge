# Final audit of Phase 1

Date: 2026-12-23. Audited commit: `565697187800200e2c1a83d32ec6fa145a5e4c07`,
[PR 8](https://github.com/09Tanish/FlowForge/pull/8). Corrections are in the same pull request.

> **Limit on independence.** The same AI session wrote Phase 1, audited it and corrected it. No other person or
> separate session has reviewed the code.

## Result

**The architecture and the state machine are right. Four P2 defects and one P3 defect in the engine and the API had to
be corrected, and are.** The audit left no new finding open. Six older ones remain, none of them critical or high:
see [technical debt](../TECHNICAL_DEBT.md).

The audit read the code of the core, storage, API and engine against decisions 0002 to 0008, not the earlier reports.
Suspected defects were first measured or shown with a failing test on the audited commit.

## Defects found and corrected

### F-19 (P2) Some runs couldn't be cancelled

- **Cause:** the API built the execution plan before cancelling. That fails if this release lacks a node type or version
  of the workflow, or can't read the definition. The answer was `409 version_not_runnable`, and the run stayed
  forever.
- **Correction:** cancelling never needed the connections between the steps, so the core now has `cancel`, which works from
  their states. `apply_event` uses it too. There is still one state machine.
- **Proof:** `test_engine_cancellation.py`: missing type, missing version, unreadable definition, no engine, repeated requests,
  after deployments, together with the last result, and late results. All with PostgreSQL. 6 of 7 failed before.

### F-20 (P2) Hanging handlers could use up the engine

| Question | Before | Now |
| --- | --- | --- |
| Can repeated timeouts exhaust the capacity? | **Yes.** Handlers shared the default threads of Python, 8 on this machine. Later steps waited for one and failed with `timeout` without having started. | No step starts without a free thread |
| Does an abandoned handler take a place? | No, so their number wasn't limited by the setting | Yes, until it returns |
| Can stopping be blocked? | **Yes.** Python waits for such threads before it exits. The process had to be killed. | No |
| Do threads and memory pile up? | Up to the default threads | Up to `ENGINE_CONCURRENCY` |
| Can it disturb another attempt? | No | No, now also tested |

If hanging handlers hold every place, the engine saves the failures, ends with exit code 1, and Compose starts it again.
**A thread still can't be ended.** That is stated in
[what can be interrupted](../architecture/node-execution.md#what-can-be-interrupted). Proof: `test_engine_resources.py`.

### F-21 (P2) One valid step could block the engine for 20 seconds

`core.map_fields` may name 200 fields, and all may point to the same value. With 1 MB of data the engine first checked
and wrote 200 MB, and then refused it: 17 to 23 seconds and about 400 MiB for one step. Four of them together would
have exceeded their time limit, which made F-20 reachable with a built-in node. The documentation said that built-in
nodes can't hang. Now it takes about 0.01 seconds. Proof: `test_repeating_a_large_value_is_refused_quickly`.

### F-22 (P2) Runs that can't continue delayed the others

After each such run the loop paused for 1 to 5 seconds. With about 15 of them, for example after going back to an older
release, the pauses filled the whole minute, and healthy runs hardly moved. Now there is no pause. Proof:
`test_many_unusable_runs_do_not_delay_the_others`, with 20 of them.

### F-18 (P3) An accepted run input could be too large for the first step

The API limited the request to 1 MiB, but `1e15` is stored as `1000000000000000.0`. An input could therefore be accepted and
then fail in the first step. The API now measures the stored form and answers 413. Proof:
`test_an_input_that_grows_when_it_is_stored_is_refused`.

### In the tests

A failed test could leave an engine process behind, which then executed the runs of the next tests and hid a
defect that had been put in on purpose. The tests now end every engine they started.

## Areas

| Area | Result | Basis |
| --- | --- | --- |
| Architecture | PASS | The core has no input or output, which CI checks by installing it alone. Orchestrator and worker don't call each other. Redis isn't used for execution. |
| State machine | PASS | One table of transitions, one place that decides. Hundreds of random runs. |
| Transactions | PASS | State, output, attempt and event are saved together. The new tests break the connection before and after the commit. |
| Determinism | PASS | A decision depends only on plan, state and event. **New:** each engine test sends the saved events to the core again, and has to arrive at the saved state. |
| Crash recovery | PASS | Five moments with `SIGKILL`, killed containers, killed PostgreSQL |
| Cancellation | PASS after F-19 | |
| Leases | PASS | See below |
| Resources | PASS after F-20 and F-21 | |
| Error handling | PASS after F-22 | Stable codes, no data in messages |
| Database | PASS | Constraints, indexes, upgrade and downgrade. No new migration was needed. |
| API | PASS after F-18 and F-19 | |
| Tests | PASS | Coverage and [deliberate defects](../acceptance/phase-1-acceptance.md#tests) |
| Documentation | PASS after corrections | Two statements were wrong: that built-in nodes can't hang, and why unreadable runs can't be cancelled |

## Decision 0008 under failure

| Condition | What happens | Test |
| --- | --- | --- |
| Renewal delayed for longer than the lease | The lease is over, and the worker knows it. The next renewal continues it if nobody took over. | `test_a_delayed_renewal` |
| PostgreSQL unavailable | The result is kept and saved later, while the lease lasts | `test_an_outage_of_the_database`, `test_a_worker_gives_up_when_its_lease_is_surely_over` |
| Result after the lease, before a takeover | Accepted | `test_a_result_after_the_lease_counts_if_nobody_took_over` |
| Result after a takeover | Ignored | `test_a_late_result_never_replaces_a_newer_one` |
| The same result twice | Ignored | The same, and `test_the_connection_breaks_while_a_result_is_saved` |
| Three lost attempts | `recovery_limit_exceeded`, no fourth start | `test_three_starts_at_most_in_a_row`, and with real processes `test_a_step_that_always_ends_the_engine_fails_in_the_end` |
| Cancellation during recovery | Cancelled. The attempt is `lost` or `cancelled`, whichever came first. | `test_cancelling_at_the_same_time[recovery]` |
| Cancellation during a renewal | Cancelled, and the worker drops the step | `test_cancelling_at_the_same_time[renewal]` |
| Uncertain outside effects | `outcome_unknown`, not repeated | `test_a_step_with_outside_effects_is_not_repeated` |
| Engine killed while saving an output | Nothing of it is visible, the step is repeated | `test_a_run_continues_after_a_crash[before result]` |
| Rollback while completing | No part remains | `test_a_rollback_leaves_no_part_of_a_result` |

| Must always hold | Result |
| --- | --- |
| One accepted outcome for each step | PASS |
| At most three starts because of lost attempts | PASS |
| No automatic repetition of a node with outside effects | PASS |
| No old output replaces a newer one | PASS |
| No ended run starts again | PASS |
| No accepted result disappears | PASS |
| State and events never contradict each other | PASS |

These are checked after each engine test, also in `test_everything_at_once`: two engines, broken connections, stolen leases
and cancellations at random.

## Performance

[The engine under load](../benchmarks/phase-1-load.md) and [single runs](../benchmarks/phase-1c-engine.md). In short: small runs
aren't delayed by large ones, locks and connections aren't scarce, and one process reaches about 65 steps per second because
Python is busy. One large run is limited to about 46 by the lock on it.

## Not covered

- Windows and Docker Desktop
- A review by somebody else
- Hours of continuous operation. The longest measured run took 5 minutes.
- Several machines, or clocks that differ
- A scan of the engine image (F-16)
