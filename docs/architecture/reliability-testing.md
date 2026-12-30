# Reliability tests

**The plan for Phase 2D, and its state.** All 20 scenarios were run on 2026-12-28: [18 passed, R18 only on a quiet machine. R13 and R19 missed their times](../benchmarks/phase-2d4.md). "New" in the table below says what the plan asked for. The decision is [0013](../decisions/0013-observability-and-reliability.md).

Much is there already: the [failure matrix of the delivery](delivery-failure-matrix.md), [distributed recovery](distributed-recovery.md), F-24 and fairness. Those tests mostly break **one thing for a short time with little work**. Missing are
breakdowns **under load**, **for a long time**, and **again and again**.

## Rules

- Only disposable infrastructure: a Compose project of its own (`flowforge-test<slot>`), its own ports and volumes, removed at the end. **Never** a developer's data, never production.
- A test asks before it breaks something: the name of the project has to begin with `flowforge-test`. Otherwise it refuses.
- No real services. Outside effects are the nodes in `tests/integration/nodes.py`, which write what they did to a file.
- Every test ends with [the same assertions](#assertions-of-every-scenario).
- Results are PASS, FAIL, BLOCKED or NOT RUN. A failed test stays in the report, also after a repetition that succeeds.

## Assertions of every scenario

| | Assertion | How |
| --- | --- | --- |
| A1 | Every accepted run ends | `Runs.finish()`, with a time limit |
| A2 | Sending the saved events to the core again gives exactly the saved state | `Runs.finish()` |
| A3 | One accepted result for each step, no second open attempt | Index `uq_step_attempts_open`, comparison of events, attempts and outputs |
| A4 | A step that must not be repeated was executed at most once, unless a person confirmed it | Record of the effects outside |
| A5 | Nothing remains: open attempts, expired leases, waiting steps without a time, messages, connections, processes | Queries at the end |
| A6 | Afterwards a new small run ends within twice the usual time | Measured before and after |
| A7 | No log contains the known secret of the test | Search in all output |

**Exactly-once is never asserted** for effects outside. A step that may be repeated can be executed twice, and that is right.

## Failure matrix

*Longest disruption* is a **proposal**. Values with a source were measured, the others have to be measured in 2D.4 before they become limits. Evidence is always: the log of all processes, the numbers of `/metrics` before, during and after, and the assertions with their results.

| | Scenario | Before | What is broken | Expected | Checked besides A1 to A7 | Repair | Longest disruption | Test |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| R1 | Worker ends | 4 workers, 16 steps running, queue filled | `SIGKILL` of one | Its attempts end with their leases, others go on | Losses saved within 2 s after the lease | None | Lease + 0.8 s ([F-24](../benchmarks/f24-recovery.md)) | Exists: `test_another_worker_continues`. **New:** under load |
| R2 | Orchestrator ends | 2 orchestrators, load | `SIGKILL` of the active one | The other one takes over, workers don't notice | Never two leaders | None | 1 s after a crash, 10 s if it can't be reached | Exists: `test_another_one_takes_over` |
| R3 | Dispatcher is interrupted | Load, steps being sent | `SIGSTOP` for 30 s, killed between sending and saving | Sent again, copies refused | Number of copies | None | 10 s | Exists: `test_a_frozen_orchestrator_returns…`, matrix B and C |
| R4 | PostgreSQL away | Load | Stopped for 5 s, 60 s, **10 min** | Nothing is started, results wait and are then given up to the lease. API answers 503. | Order of the events, log doesn't grow with the length | Start it | Outage + lease + 10 s | Exists for seconds: `test_an_outage_of_the_database`. **New:** 60 s and 10 min |
| R5 | Redis away | Load | Stopped for 5 s, 60 s, **10 min** | Running steps end. New runs are accepted. | No step repeated because of it | Start it | Outage + 5 s | Exists for seconds: matrix A and K. **New:** longer |
| R6 | Redis loses its data | 1,000 ready steps | `FLUSHALL` in the disposable Redis, 20 times during load | Sent again from PostgreSQL | No second attempt | None | 0.17 s, 30 s if only messages are lost ([2A](../benchmarks/phase-2a.md)) | Exists: matrix J. **New:** repeatedly under load |
| R7 | Connections used up | Load | `max_connections` below the need, and another client that takes 80 | Some requests and claims fail and are tried again. **The leader keeps its connection.** | No process ends for good, `TooManyConnections` is visible | End the client | As long as the cause, + 30 s | **New** |
| R8 | PostgreSQL answers slowly | Load | 20, 100 and 500 ms more for each packet, by the gate | Slower, but right. Leases don't end by themselves. | No lost attempts at 20 and 100 ms | None | Throughput falls in proportion | **New** |
| R9 | Network interrupted | 4 workers | One worker is cut off from PostgreSQL, from Redis, from both, for 5 and 60 s | It gives its steps up before others take them over | No result after the lease replaces a newer one | Connect | Lease + 1 s | Exists: `test_a_worker_loses_postgresql_for_too_long`, `test_one_worker_loses_redis` |
| R10 | Messages twice | Load | Each message 1 to 100 times | One claim | Refused as `duplicate` | None | None | Exists: matrix D, `test_copies_of_every_message_reach_several_workers` |
| R11 | Messages late | Load | Held back for longer than a lease | Refused as outdated, or used if still right | – | None | Reconciliation, 30 s | Exists: matrix E. **New:** with load |
| R12 | Old claims | A newer attempt runs | A result of attempt 1 arrives during attempt 2 | Ignored | The result of 2 stays | None | None | Exists: `test_a_late_result_never_replaces_a_newer_one` |
| R13 | Leases end | 100 steps, workers frozen | `SIGSTOP` for longer than the lease, then on | Repeated, the old ones give up | Losses within 2 s | None | Lease + 0.8 s | Exists: `test_many_attempts_need_only_one_turn` |
| R14 | Workers restart again and again | 4 workers | One is killed every 5 s, for 10 min | Progress never stops. Steps end by `losses_exhausted` only after 3 losses. | **Throughput above half** of the undisturbed one | None | None as a whole | Exists for one step: `test_workers_crash_again_and_again`. **New:** 10 min |
| R15 | Everything is full | All places used, 1,000 active runs, 5,000 pending | Nothing: only more work | New runs wait, nobody is forgotten | Waiting time in order of creation | None | – | Exists: `test_no_more_runs_than_allowed_are_active`. **New:** this size |
| R16 | Handlers hang | 4 workers | One type of node never ends, a quarter of all steps | Places are freed by restarting | Steps of other types go on | None | Time limit + restart | Exists: `test_an_engine_full_of_hanging_handlers_restarts`. **New:** in a fleet |
| R17 | Storm of retries | 1,000 and 3,000 runs | The service is away for 60 s, then back | Everything ends, new runs are started | New small run P99 ≤ 1 s with 1,000 ([2C.5](../benchmarks/phase-2c5.md)) | None | See the measurement | Exists: `test_new_runs_beside_many_due_retries` |
| R18 | Storm of cancellations | 1,000 running runs | All cancelled within 5 s | All cancelled, places free | No step begins afterwards | None | 10 s | Exists for one: `test_cancelling_at_any_moment`. **New** |
| R19 | Everybody wants the same run | One run with 1,000 parallel steps, 8 workers | A connection that locks it for 9 s, again and again | Others go on | Small runs beside it: today up to 8.7 s for received steps | End the client | **Today 10 s. Goal of 2D.3: 1 s, not met: the correction was [refused](../benchmarks/phase-2d-locked-runs.md)** | Exists: `test_a_run_that_stays_locked_does_not_hold_up_the_others`. **New:** for workers |
| R20 | Recovery chain interrupted | A chain of 10 runs | API killed while creating, worker killed while executing, restoration of a backup in between | Either no new run or a complete one. The chain has no fork. | Relations, reused outputs | None | None | Exists: `test_a_failure_while_creating_leaves_no_trace`, `test_a_worker_crashes_during_a_recovery_run` |

How much is new: 11 of 20 scenarios need new tests or longer ones. R7, R8 and R18 have none at all.

**How long.** R1 to R3, R6, R7, R10 to R13, R16, R18 and R20 fit into CI. The rest runs on demand, because each takes minutes.

## Stability over a long time

**Status:** see the [results](../benchmarks/phase-2d5.md#endurance). The 24 hours: NOT RUN. Nothing is claimed about a longer operation than the longest test that passed.

| | Short | Development | Overnight | Extended |
| --- | --- | --- | --- | --- |
| Duration | 30 min | 2 h | 8 h | 24 h |
| When | **Mandatory** before 2D is accepted, then before each release. An own CI job that is started by hand or at night, never for each push. | Before a change of the engine is accepted | **Mandatory** once for the acceptance of 2D | Optional. Before the first deployment. |
| Workers | 2 | 4 | 4 | 4 to 8 |
| Load, as a share of what the machine reached before | 50 % | 70 % | 60 % | 60 % |
| Breakdowns | One worker every 5 min, Redis emptied once | One of R1 to R6 every 5 min | The same every 15 min, one outage of 10 min for each service | The same every 30 min |
| Machine | A CI runner with 4 cores, 16 GB | The same | 4 cores, 16 GB, **not** a session that can end by itself | Better two machines |
| Disk | 2 GB | 5 GB | 12 GB | 30 GB |

The disk space is calculated: 200 steps per second for this machine, the share above, and [1.3 KB for each step](../benchmarks/phase-2d-baseline.md#storage) are 0.2, 1.3, 4.5 and 13.6 GB. Doubled for the write-ahead log and rounded up.

**Why the 30 minutes don't fit into today's CI:** its integration jobs may take 15 minutes. The job would need a limit of its own, and CI changes only with the approval of this plan.

**Work, mixed:** 60 % small runs (5 to 25 steps), 20 % chains with steps of 100 ms, 10 % runs of 400 steps, 5 % with retries, 4 % that fail and are continued, 1 % that are cancelled. Retries and recovery with the switch open **only in the test's own stack**. Arrivals at random times with a fixed seed.

| Measured every 15 s | It fails if |
| --- | --- |
| Memory of each process | The line through the values after the first 10 % rises by more than 5 % for each hour of the test, and by more than 20 MiB as a whole |
| Threads, open files, connections | Higher at the end without load than at the start without load. The active orchestrator is compared with the one that was active, whatever its name. |
| Messages in the stream | More than twice the backlog, or not 0 at the end |
| Size of the database | More than 20 % above what the number of steps explains |
| Healthy workers | Below the number that is running, for more than 30 s |
| Throughput | Last tenth more than 10 % below the first one |
| Lost attempts, expired leases | An expired lease that is older than 5 s, a lost attempt without a breakdown |
| Runs that don't move | A run without a new event for 5 min that isn't waiting |
| Backlog after an outage | Not worked off after twice the duration of the outage |

Memory needs care: Python doesn't give everything back, and the caches fill up to [50,000 steps](execution-engine.md#the-cache). So the first 10 % don't count.
That isn't enough for 30 minutes: the caches need 10 to 20. The tests therefore run with caches of a tenth (`--cached-steps 5000`), which are full after a minute. The limits stay the same, and a real leak shows sooner.

The report has the seed, commit, machine, all breakdowns with their times, and the raw values as `.jsonl`, like the benchmarks today. **A test that was interrupted counts as NOT RUN**, not as a shorter PASS.
