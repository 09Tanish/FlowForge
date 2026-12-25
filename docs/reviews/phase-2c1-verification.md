# Phase 2C.1: verification

Date: 2026-12-25. Milestone 2C.1 of [decision 0011](../decisions/0011-retries-and-terminal-failures.md): the rules for retries, failures, waiting steps,
deadlines and recovery runs, as pure calculation in `packages/core`. Compared with the accepted release `b97ec502eb91cfd04a2555767a395f0d32b3db45`, which is
`main` with [PR 12](https://github.com/09Tanish/FlowForge/pull/12).

> **Limit on independence.** The same AI session designed the rules, wrote the code and tested it. No other person or separate session has reviewed it.

> **Nothing here is active.** No failed step is tried again, no run has a deadline, and the API refuses format 2. That needs 2C.2 and later parts, each
> with its own approval.

## In short

| | |
| --- | --- |
| **Built** | Format 2 with retry policies and a deadline, four new failure codes with their meaning, the decision about the next attempt, the states `waiting` and `reused`, waking, deadlines, and the rules of recovery runs |
| **Format 1** | 1,513,896 answers of the old and the new core were compared, with valid and invalid workflows, events and saved states. **All are the same.** |
| **Random runs** | 100,012 runs with 942,561 events. **No rule was broken.** |
| **Protections broken on purpose** | 58 chosen ones, and 513 small changes of the new code. All 58 are noticed, and all 513 except six, which [can't change anything](#the-six-that-nobody-notices). |
| **Tests** | 1,261 instead of 878. All earlier ones still exist. |
| **Speed** | Format 1 as before, except planning: 20 to 40 % longer, at most half a millisecond with 100 nodes. [Benchmark](../benchmarks/phase-2c1.md) |

## What was built

| Part | Where | Described in |
| --- | --- | --- |
| Format 2: `retry` for each node, `limits.deadline_seconds`, a generated JSON Schema, structured errors | `definition.py`, `retries.py`, `validation.py`, `serialization.py` | [Workflow definition](../architecture/workflow-definition.md#format-2), [versions](../architecture/workflow-versioning.md) |
| Contract of a node: `repeatable` and `failures`. The handlers had `repeatable` before, and have nothing of that kind any more. | `contracts.py`, `builtin.py` | [Node contracts](../architecture/node-contracts.md#repeatable) |
| Kinds of failures: 17 codes, each with a category, whether a policy may name it, and whether it proves that nothing happened outside | `failures.py` | [Kinds of failures](../architecture/failure-classification.md) |
| Policy, delay and budget | `retries.py` | [Retry policy](../architecture/retry-policy.md) |
| States, events, counters, waking and deadlines | `states.py`, `planning.py` | [States and counters](../architecture/retry-state-machine.md) |
| Recovery runs: what is taken over, what needs a confirmation, what is refused | `recovery.py`, and `StartRun` in `planning.py` | [Recovery runs](../architecture/dead-letter-management.md#recovery-runs) |

**Two changes outside the core.** The engine asks the core what follows a lost attempt, instead of having the rule itself. And the tables keep the old lists of
states and codes, because more need a migration. Neither changes what happens.

**What users can see:** `/openapi.json` lists two more states and four more codes. The two documents were compared, and nothing else differs. No answer
contains the new values.

## Format 1 behaves as before

`packages/core/tests/compatibility.py` loads the accepted core from Git beside today's. Both get the same random documents and events: chains, wide and
branching workflows, nested conditions, merges, skipped paths, failures, lost attempts, repeated and late reports, cancellations, restarts, and invalid
documents. Every answer has to be equal, also every error with its code, message and place.

```bash
uv run python packages/core/tests/compatibility.py --workflows 20000 --seed 1 --processes 4
```

| Compared | Answers |
| --- | --- |
| Reading: accepted, refused | 15,431 and 4,569 |
| Validation, of the document and of its text | 40,000 |
| Saved text, byte by byte | 15,431 |
| Order and graph: valid, refused | 13,381 and 2,050 |
| Events: accepted or ignored | 133,724 |
| Events: refused, with five different errors | 140,178 |
| Checking a saved state: accepted, refused | 274,989 and 12,294 |
| Cancelling, active inputs, progress | 861,849 |
| **Together** | **1,513,896, all the same** |

A second run with seed 7 compared 756,368 more, also without a difference. The JSON Schema of format 1 is the same text. CI repeats a small part each time,
and a test makes sure that the comparison reaches every kind of answer.

**No intended difference** in behaviour. One was found that has always been there: `"schema_version": true` counts as 1. It is
[described](../architecture/workflow-versioning.md#migration) and was left as it is.

## Random runs

`packages/core/tests/simulation.py` invents workflows with policies, deadlines and nodes with effects, and plays runs with a clock and random numbers of its own.
Workers fail and disappear, reports come late, twice or contradict each other, time stands still or jumps, people cancel, and failed runs are
continued, also several times. After each event it checks the rules, with a bookkeeping of its own that uses nothing from the core.

```bash
uv run python packages/core/tests/simulation.py --runs 100000 --seed 1 --processes 4
```

| What happened | Times | | What happened | Times |
| --- | --- | --- | --- | --- |
| Runs | 100,012 | | Final: `not_in_policy` | 20,020 |
| … of 31,032 workflows, so 68,980 are recovery runs | | | Final: `outcome_unknown` | 26,754 |
| Events | 942,561 | | Final: `permanent` | 5,409 |
| Retries | 40,673 | | Final: `retries_exhausted` | 4,203 |
| Woken steps | 31,078 | | Final: `time_exhausted` | 7,976 |
| Runs that could only wait | 29,263 | | Final: `losses_exhausted` | 1,966 |
| Lost attempts | 30,025 | | Final: `run_already_failed` | 3,099 |
| Runs beyond their deadline | 2,395 | | Repeated reports: duplicate, late | 92,268 and 33,533 |
| Cancelled runs | 9,228 | | Refused: contradiction, wrong number | 4,384 and 40,974 |
| Reused results | 71,981 | | Confirmed by a person | 27,694 |
| **Most starts of a step** | **13** | | **Broken rules** | **0** |

A second run with seed 7 and 400,004 runs didn't break a rule either. The rules that are checked after each event:

- A step never starts more often than its policy and the limit of lost attempts allow. Counters never fall and are never negative.
- One accepted result for each step. No later report changes it.
- Nothing starts before everything it needs has ended, and nothing that waits starts early.
- After an uncertain outcome of a node with effects, nothing is repeated without a person.
- Reused steps are never executed. A run that has ended doesn't change any more.
- Every run ends. After an end that isn't a success, a recovery run follows, until one succeeds or the chain is long enough.
- All events of a run, played again from the beginning, lead to the same state.

## Test plan

| | Covered by, in the core | What remains for real services |
| --- | --- | --- |
| T-1 Failure, then success | `test_a_failure_then_success` | Saving and executing, 2C.2 |
| T-2 Permanent failure | `test_each_question_comes_before_the_next_one`, `test_an_exhausted_policy_leaves_only_the_failure` | 2C.2 |
| T-3 Retries used up | `test_failures_and_losses_in_turn_come_to_an_end` | List of failures, 2C.3 |
| T-4 Crash during a retry | `test_a_lost_attempt_after_a_retry_starts_again_and_keeps_the_numbers` | Real processes, 2C.2 |
| T-5 Lost again and again, in turn with failures | `test_no_order_of_failures_and_losses_goes_beyond_the_limit` | Real processes, 2C.2 |
| T-16 Format 1 | `test_compatibility.py`, and all earlier tests of every part | – |
| T-17 Format 2 | `test_format_2.py`, `test_retries.py` | Through the API, 2C.2 |
| T-26 Random runs | `test_simulation.py` and the runs above | – |
| T-27 Broken protections | [Below](#broken-on-purpose) | Those of later parts |
| T-6 Unknown outcome | `test_a_step_with_effects_is_only_repeated_if_nothing_can_have_happened` | One effect with a real node, 2C.2 |
| T-7, T-9 Repeated and late reports | `test_every_event_in_every_state`, `test_a_late_failure_never_replaces_an_accepted_result` | Two database sessions, 2C.2 |
| T-8 Woken twice | `test_every_event_in_every_state`: the second one is ignored | Two orchestrators, 2C.2 |
| T-10 Cancelled while waiting | `test_nothing_is_woken_after_the_run_has_ended`, `test_cancelling_a_parked_run_needs_no_plan` | 2C.2 |
| T-18 Recovery after confirmed effects | `test_a_chain_of_runs_never_repeats_what_succeeded` | A node that counts its effects, 2C.4 |
| T-19 Deadline | `test_a_run_ends_exactly_at_its_deadline`, `test_the_first_recorded_end_wins` | 2C.2 |
| T-11 to T-15, T-20 to T-25, T-28 | Not possible without services | 2C.2 to 2C.4 |

## Broken on purpose

### 58 chosen protections

Each was broken in a copy of the repository, and the tests of the core were run. At least one fails for each.

| Protection | Broken in these ways |
| --- | --- |
| Limit of retries | One more allowed. Only in the decision. Only in the state machine. Counted anew at each start. Not counted. |
| Limit of lost attempts | One more allowed. Retries count as losses. No limit. 13 written down as a number. |
| Number of the attempt | Earlier numbers accepted. Numbers skipped. |
| Accepted result | Replaced by a contradiction. A repeated failure uses up another retry. |
| Deadline | A moment later. Never. After a retry that is due. The run succeeds. Runs that have ended are ended again. Half as long. |
| Time for retries | Ignored. Delays aren't shortened. A clock that goes back gives more. |
| Delay | Beyond the longest. Only the upper half. No jitter. Always jitter. No maximum. The wish of the service is ignored. |
| Effects outside | A loss is always repeated. Uncertain failures are repeated. Contracts are repeatable by default. An author can override the contract. `service_failed` promises too much. |
| Policy | Its list of codes is ignored. Permanent failures are retried. Unlimited retries can be written. Codes that never help are accepted. |
| Run that has failed | Retries are still planned. The decision doesn't look. |
| Cancellation | Waiting steps stay. A cancelled step accepts results. Cancelled steps are woken. |
| Waiting | Can be executed. Counts as ended. Woken early. A retry starts without waiting. |
| Reused steps | Executed again. May be started. Their outputs don't count. Skipped steps stay open. |
| Recovery | No confirmation needed. Interrupted steps are forgotten. Of another version. Of a run that still goes on. Counters go on. |
| Format 1 | Format 2 is accepted by default. Format 1 has retries. It is read with a retry. |

One of them, no limit of lost attempts, first made a test run without end instead of failing. The test now gives up after 100 starts and fails.

### 513 small changes

A script changed every new line of the core in all simple ways, one at a time: comparisons, `and` and `or`, conditions left out, numbers, results,
errors that aren't raised. A run without end counts as noticed.

- **491 were noticed at once, and 22 weren't.**
- 16 of these showed something that no test checked, and now one does. Among them: a first delay of two hours against the time that is filled in, whether a run is parked, a
  skipped step with attempts, a cancelled step in a run with a deadline that still goes on, the explanation when a policy has no effect, and that
  decisions can't be changed afterwards. **None was a defect.**

#### The six that nobody notices

| Change | Why it can't change anything |
| --- | --- |
| `retries.py`: a missing first delay counts as 1 instead of 0 | It is only missing if it is wrong itself. The other value is at least 1 at this point, so it is neither shorter than 0 nor than 1. |
| `planning.py`, `decide_failure`: "or there is no policy" left out | Without a policy there is always a reason already. The words only tell the type checker. |
| The same line: the reason that is filled in left out | For the same reason it is never used |
| `planning.py`, `_is_possible`, twice: `None` instead of `False` | The only caller asks whether it is true, and neither is |
| `validation.py`: nodes of an unreadable document in format 1 are read as in format 2 | Only nodes that format 1 has accepted get there. They have no policy, so both give the same node without one. |

## Findings on the way

| Finding | What was done |
| --- | --- |
| The accepted page about [policies](../architecture/retry-policy.md#what-todays-nodes-can-have) said that `core.manual_start` and `core.constant` can't fail. Both can report `output_too_large`. | Corrected in the page and in the contracts. A test compares the contracts with what the handlers really do. |
| `"schema_version": true` counts as 1, since Phase 1 | Left as it is, because correcting it would refuse documents that are accepted today. Described. |
| The table of F-24 in the technical debt was squeezed into one line and couldn't be read | Corrected, with the same numbers |

**No accepted decision was changed.**

## Tests

| | Before | Now | Result |
| --- | --- | --- | --- |
| Core | 283 | 660 | All pass |
| Shared, engine and API without services | 181 | 187 | All pass |
| Integration with PostgreSQL and Redis, among them delivery, distributed workers and the 33 of F-24 | 358 | 358 | All pass, in seven parts: 61, 67, 47, 138, 6, 6 and 33 |
| Web | 39 | 39 | All pass |
| End-to-end in a browser | 17 | 17 | All pass |
| **Together** | **878** | **1,261** | |

Coverage of the core by its own tests: **99.8 % of the lines** (1,272 of 1,275) and **99.5 % of the branches** (364 of 366). The three lines are the error that a
handler raises, which the tests of the engine use. The two branches are ends of `match` that can't be reached. CI requires 95 %.

**Changed tests:** whoever built a handler with `repeatable` now gives it to the contract, because it moved there: two files of integration tests, their
helpers, one test of the engine, a demonstration and a benchmark. They check the same as before. The list of modules that the core may import has `datetime`
in addition, and a new test makes sure that nothing in the core reads a clock.

## Checks

| Check | Result |
| --- | --- |
| PR 12 merged as authorized, with the guard on `0e8ffc9` | PASS, as `b97ec50` |
| CI on `main` [after that merge](https://github.com/09Tanish/FlowForge/actions/runs/51736246504) | PASS, 8 of 8 |
| Ruff, format and mypy (strict, 124 files) | PASS |
| 847 tests without services, from a fresh checkout | PASS |
| 358 integration tests with PostgreSQL 17.12 and Redis 8.12.2, among them the 33 of F-24 | PASS |
| ESLint, Prettier, TypeScript and 39 tests of the web interface, from a fresh checkout | PASS |
| Compose from a fresh checkout, with four workers: all services healthy | PASS |
| 17 end-to-end tests in a browser against that stack | PASS |
| That stack refuses format 2 with `unsupported_schema_version`, and `retry` or `limits` in format 1 | PASS |
| [Demonstration C](../demonstrations/phase-2b.md) of 2B, a worker is killed: only its four steps are lost and repeated, and each step has one result | PASS |
| 100,012 random runs, seed 1 | PASS |
| 1,513,896 comparisons with the accepted core, seed 1 | PASS |
| 58 chosen breakages | PASS, all noticed |
| 513 small changes | PASS, 507 noticed and six explained |
| Links between the documents | PASS |
| CI for this branch | See [PR 13](https://github.com/09Tanish/FlowForge/pull/13) |
| Retries, waiting and deadlines with real services | NOT RUN: they don't exist before 2C.2 |
| The other demonstrations, and the benchmarks of engine, delivery and workers | NOT RUN: what they show didn't change. The costs of the core were measured directly. |
| Windows and Docker Desktop | NOT RUN: no such machine |

## Limits

- **Nothing was tried with real retries**, because nothing executes them. Whether saving, waking and deadlines work together with several processes will only be
  known in 2C.2.
- **The random runs check the rules that somebody thought of.** The bookkeeping beside the core was written by the same author.
- **The types of nodes with effects exist in tests only.** Whether a real connector reports its failures honestly can't be checked before Phase 4.
- **`decide_failure` looks at all steps.** With 10,000 that takes 0.4 ms.

## What is missing for 2C.2

**The rules are ready to be used.** Nothing in them has to be decided again. 2C.2 has to supply:

| Needed | Where the core expects it |
| --- | --- |
| Migration 0005: `retries`, `retry_at` and `final_reason`, the deadline of a run, the longer lists of states and codes, `waiting` in the indexes | `Step.retries`, `StepState`, `FailureCode`, `RunFailureCode`, `FinalReason` |
| The time since the first start, from the clock of PostgreSQL, and a random number | `elapsed` and `chance` of `decide_failure` |
| The time of the next attempt, saved together with the event | The delay in `Retry`, then `StepRetryScheduled` |
| Finding what is due, and waking with the lock on the run | `wake`, with all that are due at once |
| Finding runs whose deadline has come, before anything else is decided about them | `deadline_of`, `expire` |
| Runs that only wait don't count towards the limit of runs in progress | `is_parked` |
| Workers that say which formats they know, and the switch | `formats` of `validate_text` |
| An idempotency key for handlers | Not part of the core |

**Before it starts:** the owner's acceptance of 2C.1 and an approval of its own. It doesn't depend on open questions. The weakness that a worker waits for a locked run with
everything it has received, by [up to 8.5 seconds](../TECHNICAL_DEBT.md#planned-improvements), matters more with waiting steps, so 2C.2 should measure it again.
