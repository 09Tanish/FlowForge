# Milestone 2C: compatibility, tests and plan

**All four milestones are accepted, and [2C as a whole](../acceptance/phase-2c-acceptance.md)**: 2C.1, the rules in the core, 2C.2, their execution, 2C.3, the
[list of failures with reviews](../reviews/phase-2c3-verification.md), and 2C.4, [recovery runs](linked-recovery.md). The [switch](#the-switch) is closed, so retries,
deadlines and recovery runs can't be used yet. The list of failures doesn't need it. This page says how retries, failures and recovery can be added to what exists, how that is tested
and in which steps it is built. The decisions are in [0011](../decisions/0011-retries-and-terminal-failures.md), and the design is in four pages:
[states and counters](retry-state-machine.md), [policy and failures](retry-policy.md), [scheduling and storage](retry-scheduling.md), [failed runs and
recovery](dead-letter-management.md).

## What existed before 2C, and what was missing

| Needed | Before | 2C adds |
| --- | --- | --- |
| Several attempts with numbers | Yes, for lost attempts | Attempts after failures |
| One accepted result | Yes | – |
| Codes for failures | 13 | 4, and the rule which may be retried |
| Counter for lost attempts | The number of the attempt | A second number, so that both can be told apart |
| A time in the future | No | `retry_at`, and the search for due steps |
| Delivery, claims, leases, recovery after crashes | Yes | – |
| Reason why there is no further attempt | No | `final_reason` |
| List of failures, continuing a run | No | Both |
| Format with policies | No | Format 2 |

## Format 2

| | Format 1 | Format 2 |
| --- | --- | --- |
| `schema_version` | 1 | 2 |
| `retry` of a node | Refused as unknown | Allowed: see [the policy](retry-policy.md#fields) |
| `limits` of the workflow | Refused as unknown | Allowed |
| Everything else | – | The same |

- **Format 1 keeps its own model and stays as it is.** Its examples, its schema and its tests stay, too.
- **A saved version is never rewritten.** When it is read, a pure function adds "no retries, no deadline" in memory. So the engine knows only one
  model, and the text in PostgreSQL stays the evidence of what ran.
- **Both formats can be written.** A request without `schema_version` still means format 1, so existing programs go on working.
- A draft changes to format 2 when a `PATCH` sends `"schema_version": 2`. All its fields are valid there. There is no way back for that draft.
- Publishing copies the draft with its format. A run uses the version it started with, as today.
- `workflow-definition.v2.schema.json` is added beside the existing [schema](workflow-definition.schema.json).

**Workflows of format 1 behave exactly as today**: a reported failure ends the step, and a lost attempt is repeated at once, three starts at most. The
prototype compared old and new rules with 17,274 random workflows and 1.4 million events. The results were the same.

## Updating

The order is the one that [exists already](distributed-workers.md#updating-to-a-new-version), with the switch as the last step:

| | Step | If it is skipped or comes too early |
| --- | --- | --- |
| 1 | Backup | There is no other way back after step 6 |
| 2 | Migrations | New processes can't work, because columns are missing. Old ones work on the new tables. |
| 3 | Workers | They would leave runs of format 2 alone |
| 4 | Orchestrator | It wouldn't wake anything. Such runs would wait. |
| 5 | API, then web interface | See the table below: the old API can't show a waiting step, and an old web interface can't show a reused one. The new web interface needs the new API. |
| 6 | **Open the switch** | Before that, no data exists that 2B can't read |

With Docker Compose on one machine, 2 to 5 are one command.

### The switch

`API_RETRIES_ENABLED`, a setting of the API. It stays `false` until the owner accepts 2C. Then the default changes, and a later release removes it.

| | Closed | Open |
| --- | --- | --- |
| Creating or changing drafts in format 2 | `422 invalid_format`, as today | Allowed |
| Publishing them, and creating runs of them | `409 retries_not_enabled` | Allowed, if no old worker is there |
| Recovery runs | `409 retries_not_enabled` | Allowed, if no old worker is there |
| List of failures, reviews | Allowed | Allowed |
| Format 1 | Allowed | Allowed |

**Old workers:** each worker reports in the [registry](worker-registry.md) which formats it can read. Before publishing format 2 and before a recovery
run, the API asks whether a worker that isn't offline lacks it. If so, the answer is `409 workers_outdated`. If no worker is running, nothing speaks
against it.

**What the check can't see:** the orchestrator isn't in the registry, and an old worker can be started later. Both leave such runs alone and do no
harm, but the runs wait. Closing the switch again stops new use. Runs that exist go on.

**Corrected in 2C.4:** for recovery runs that was only true of processes of 2B, with which it had been tested. Those of 2C.1 to 2C.3 know the state `reused`, but not where the results are.
They would have skipped every step after a reused one and called the run a success. Migration `0007` therefore has a [trigger that refuses them](linked-recovery.md#old-processes), so it is true of all.

### Old processes and new data

Tested with the real processes of 2B on the proposed tables. This is what would happen without the switch. With the real tables, and 2C.3 as well, it was [repeated in
2C.4](../reviews/phase-2c4-verification.md#the-update-from-2b).

| Old process | A run of format 2 | One step that is `waiting` or `reused` |
| --- | --- | --- |
| Orchestrator | Leaves it `pending` and logs it. Other runs continue. | Leaves the run alone. Other runs continue. |
| Worker | Doesn't execute its steps. Other runs continue. | The same |
| API | The workflow itself can't be read, checked, published or started: `500`. Lists, its runs and cancelling work. | **The list of all runs, the run, its steps and cancelling give `500`.** Events and operations work. |
| Web interface | Shows its runs | Can't show the runs, because the API doesn't answer |

So nothing would be executed wrongly, but **one waiting step would make the old API useless**. That is why the switch isn't optional.

### Today's code on the new schema

300 of the 325 integration tests of 2B were executed unchanged on the proposed tables. The other 25 need containers and were left out. 294 passed, and
6 failed, all for a reason that was expected:

- 5 tests of the migrations: they name the latest one, compare the tables with today's or try the way back.
- 1 test that PostgreSQL refuses impossible rows. It uses `waiting` as its example of a state that doesn't exist. The row is still refused, by another
  rule.

### Going back

| Situation | Code | Tables |
| --- | --- | --- |
| The switch was never open | Any process can go back to 2B, because it can read everything that was saved | The migrations can be undone. The final reasons saved until then are lost. |
| There is a draft or version of format 2, a recovery run, or a step that waits | **No.** Only with the backup of step 1. | Undoing refuses, says why and changes nothing |
| There are only reviews | Yes | Undoing would delete them, so it refuses, too |

## Test plan

"Core" are tests without services. "Integration" uses real PostgreSQL and Redis. "Processes" kills, freezes and cuts off real processes, with the
fixtures of 2B. The built-in nodes can't fail temporarily, so the tests register their own types of nodes. One of them counts its effects outside
FlowForge.

| | Scenario | Expected | Level |
| --- | --- | --- | --- |
| T-1 | Temporary failure, then success | Two attempts: `retry_scheduled`, `succeeded`. `retries` is 1. The second doesn't start before `retry_at`. The steps after it run once. | Core, integration |
| T-2 | Permanent failure, with a policy | One attempt, reason `permanent`. Pending, ready and waiting steps are cancelled, the run has failed. | Core, integration |
| T-3 | Retries used up | `max_retries` + 1 attempts, reason `retries_exhausted`. The run is in the list of failures. | Core, integration |
| T-4 | Worker crash during a retry | Attempt 2 is `lost`, attempt 3 starts without a delay. `retries` stays 1. | Processes |
| T-5 | Lost again and again, also in turn with failures | 3 starts without failures. Never more than `max_retries` + 3 in any order. | Core with random orders, processes |
| T-6 | Unknown outcome outside | Timeout or crash of a node with effects: one start, one effect, reason `outcome_unknown`. Never a second start by itself. | Processes |
| T-7 | The same failure is reported twice, because the first answer got lost | One retry, one event, and `retry_at` doesn't change | Integration |
| T-8 | Two orchestrators wake the same step | One event `step_retry_due`, one execution | Integration |
| T-9 | Late success of an earlier attempt, while the step waits | Ignored. No output is saved, the step goes on waiting. | Integration |
| T-10 | Cancelled while waiting | Run and step `cancelled` together, `retry_at` empty. Nothing starts later. Works without orchestrator and worker. | Integration |
| T-11 | Redis is stopped and emptied during the delay | The retry starts at its time, or when Redis is back | Processes |
| T-12 | PostgreSQL is interrupted: while a failure is reported, and while steps wait | Either the retry is saved, or the attempt counts as lost. Never neither and never both. What became due starts afterwards. | Processes |
| T-13 | The orchestrator is killed during the delay, and in the middle of waking | The next one wakes the step. Each attempt starts once. | Processes |
| T-14 | 10,000 runs with a retry that is due at the same moment | All end. No attempt runs twice, never more than 20 wait in Redis, and no transaction takes longer than 100 ms. How long others wait is measured. | Benchmark, and a smaller one in integration |
| T-15 | Four workers compete for 1,000 due retries | Each attempt has one lease and one result | Processes |
| T-16 | Workflows of format 1 | All tests of Phases 1 to 2B pass and still check the same. Only those that name the tables or change `repeatable` are adapted. The saved text stays the same, byte by byte. | All |
| T-17 | Workflows of format 2 | Every field of the policy has the effect that is described. Defaults are filled in. Every invalid example of the [policy page](retry-policy.md#what-is-refused) is refused. | Core, integration |
| T-18 | Recovery after confirmed effects | The node that counts its effects still says 1 after a recovery, and after a recovery of that recovery. Later steps get its result. | Integration, end-to-end |

Needed as well, because the design has these parts:

| | Scenario | Expected | Level |
| --- | --- | --- | --- |
| T-19 | The deadline passes while steps wait, are ready or in progress, and while no orchestrator is active | Run `failed` with `deadline_exceeded`, everything else `cancelled`. Late results are ignored. | Integration |
| T-20 | 1,001 waiting runs | A new run starts at once | Integration |
| T-21 | A retry is due in a run that 8 workers use without a pause | It is woken within 2 seconds, by [the rules](transaction-boundaries.md#when-a-run-is-always-in-use) that corrected F-24 | Processes |
| T-22 | Switch closed, and an old worker while it is open | The answers of the [table above](#the-switch), and nothing is saved | Integration |
| T-23 | Undoing the migrations with new data | Refused, and nothing has changed | Integration |
| T-24 | Two people ask for a recovery at the same time | One run, and both get it | Integration |
| T-25 | Recovery without the confirmation that is needed | `409`, and nothing is created | Integration |
| T-26 | Random runs with failures, crashes, cancellations, deadlines and recoveries | All rules hold after each step, as in the prototype | Core |
| T-27 | Every protection is broken on purpose | At least one test fails for each, as in 2A and 2B | All |
| T-28 | A node that hangs, with retries | Each attempt ends with `timeout` on time. A result of the first execution that comes during the second is ignored. A worker whose places are all held ends itself and is replaced, as today. Other runs continue. | Processes |

## Performance

Expected before anything was built. What the real code needs is [measured](../benchmarks/phase-2c2.md).

| Situation | What it costs | Where the number is from |
| --- | --- | --- |
| 10,000 waiting steps | Looking for due ones under 0.1 ms, a pass of the dispatcher 0.3 ms, index up to 0.9 MB | Measured |
| 100,000 waiting steps | The same times, index up to 8.9 MB. Checking them after a start 0.4 s. | Measured |
| 10,000 retries due at once | Ready after 1.7 s, executed after at least 43 s | Measured, and calculated with the 230 steps/s of 2B |
| 100,000 due at once | Ready after 17 s, executed after at least 7 minutes | Calculated |
| Service away for a minute, 10,000 steps | At most 248 calls in a second after it is back | Simulated |
| Many cancellations | A run with 10,000 waiting steps 0.14 s. 2,000 waiting runs, four at a time: 303 in a second. | Measured |
| Long histories | A retry adds one attempt and three events, together about 0.5 KB. 100,000 retries are 53 MB. The engine never reads the history. | Calculated from the size of the rows |
| Steps without any retry | About 2 % more time in PostgreSQL, close to the noise | Measured |

### Benchmarks

2C.2 to 2C.4 measure these with the real processes, on the machine and with the method of [2B](../benchmarks/phase-2b.md). A missed goal is reported
and not hidden. Results so far: [2C.2](../benchmarks/phase-2c2.md), [2C.3](../benchmarks/phase-2c3.md) for the page of failures, and [2C.4](../benchmarks/phase-2c4.md) for recovery runs and all of them once more.

| Measurement | Goal |
| --- | --- |
| Looking for due steps, with 100,000 waiting | ≤ 1 ms |
| Making 10,000 due steps ready | ≤ 5 s, and no transaction longer than 100 ms |
| A pass of the dispatcher beside 100,000 parked runs | ≤ 5 ms |
| From due to ready, for 99 % of the steps, without overload | ≤ 1 s |
| Steps per second without retries, compared with 2B | At most 5 % fewer |
| Cancelling a run with 10,000 waiting steps | ≤ 1 s |
| First page of failures, with 100,000 failed runs | ≤ 50 ms, through the API |
| Transactions per second while nothing happens. 2B: 7.2. | ≤ 12 |
| A small run beside 10,000 runs that were just woken | No goal: measured and reported, because it decides whether [more fairness](retry-scheduling.md#storms-and-fairness) is needed |

### Numbers for milestone 2D

All of them follow from rows that 2C saves, so 2D can also look back. Labels are the type of node, the code and the reason, **never** a run, a
workflow, a name or a message.

| Question | Metric | Labels |
| --- | --- | --- |
| How often is something tried again? | `flowforge_step_retries_total` | Type, code |
| Do retries help? | `flowforge_retried_steps_total` | Type, succeeded or failed |
| Why do steps fail for good? Includes used-up retries and unknown outcomes. | `flowforge_steps_failed_total` | Type, code, reason |
| How much is waiting? | `flowforge_steps_waiting_for_retry`, `flowforge_runs_parked` | – |
| Are retries on time? | `flowforge_retry_lag_seconds`, from due to ready | – |
| How many attempts get lost? | `flowforge_attempts_lost_total` | Type |
| How many runs fail? | `flowforge_runs_finished_total` | State, code of the run |
| Does continuing help? | `flowforge_recovery_runs_finished_total` | State |
| Is somebody looking at the failures? | `flowforge_failures_open` | – |

2C itself only adds the waiting steps and parked runs to `GET /operations`.

## Milestones

Each has its own branch, pull request, tests, documents and report, and starts after the one before was accepted. The switch stays closed until the
end of 2C.4.

| | Contents | Done when |
| --- | --- | --- |
| **Before 2C.1**: accepted | [F-24](../reviews/f24-lock-starvation.md): lost attempts in busy runs are noticed in time | The measurement was [repeated](../benchmarks/f24-recovery.md), and tests fail without the correction. The owner accepted it on 2026-12-25. |
| **2C.1** Rules: accepted | `repeatable` and the possible failures in the contract of each type. Four codes, the [matrix](retry-policy.md#which-failure-means-what), the decision about the next attempt. Format 2 beside 1 with its schema and checks. States `waiting` and `reused`, all events, `wake`. | T-1 to T-5, T-16, T-17 and T-26 in the core. Format 1 is compared with today's rules. Nothing changes for users: the API still refuses format 2. The owner accepted it on 2026-12-25. |
| **2C.2** Execution: accepted | Migration 0005. Saving failures and retries, waking, parked runs, deadlines. The registry reports formats. Handlers get the identity of the operation. API and web interface can show waiting steps. The switch, closed. | T-1 to T-17, T-19 to T-23 and T-28 with real services and processes. Benchmarks. The owner accepted it on 2026-12-25. |
| **2C.3** Failures: accepted | Migration 0006. List, details, attempt history, reviews, page in the web interface | The [contracts](dead-letter-management.md#api) are tested, with 100,000 failed runs |
| **2C.4** Recovery and acceptance: [accepted](../reviews/phase-2c4-verification.md) | Migration 0007. Recovery runs with confirmation, in API and web interface. Then everything together: update from 2B with old and new processes, all scenarios, all benchmarks, demonstrations. | T-1 to T-28. The owner accepts 2C and decides about the switch. |

**Changed from the suggested three:** recovery runs get a milestone of their own, because they touch the start of a run, the loading of inputs, the
API and the web interface. Together with the list, reviews and the acceptance they would be too much for one review.

**Another order is possible.** 2C.3 needs only `final_reason` from 2C.2, and 2C.4 doesn't need retries at all. No built-in node benefits from retries
before Phase 4, but every failed run benefits from being continued. If that is more urgent, 2C.4 can come before 2C.2.

**Two details for 2C.1:** the tables take their allowed values from the lists in the core, so a new state there would require a migration at once.
2C.1 keeps the lists of the tables separate until 0005 exists. And two helpers of the tests make `core.pass_through` non-repeatable through its
handler. As the contract decides then, they need a type of node of their own. What these tests check stays the same.

## Risks

| Compatibility | What limits it |
| --- | --- |
| **No way back** to 2B after the first use | Switch, backup before it is opened, refusal to undo the migrations |
| The switch is opened too early | Check of the workers. The order above. The rest is up to the person who opens it. |
| Programs that read the API may not expect new states, outcomes, codes and events | Nothing old changes or disappears. Documented before the switch opens. |
| A type of node wrongly says that it may be repeated, or that nothing happened | A test for each type. In 2C only test nodes have effects at all. |
| Both formats have to be kept working | Format 1 is frozen, and its tests stay |

| Performance | What limits it |
| --- | --- |
| After an outage of FlowForge, everything that became due is due at once. Others would wait for one turn of all these runs. | Backlog and rank. Measured in 2C.2, then decided: since 2C.5, new runs and retries [share places and turns](retry-scheduling.md#storms-and-fairness). |
| After such an outage, more runs than the limit would be in progress | Since 2C.5, due retries wait for [places](retry-scheduling.md#places) |
| Many workflows together overload a service that has just come back | Jitter. A limit for each service comes with the connectors. |
| A busy run delays its own retries | The waking queues for the run, as the recovery does since [F-24](../reviews/f24-lock-starvation.md). Who waits holds nothing else, and has a limit. |
| A node that hangs [keeps a place](retry-policy.md#which-failure-means-what) after each timeout, so with retries one step can hold several | The worker ends itself when all of its places are held, as today. Connectors need shorter time limits of their own. T-28. |
| The numbers are from a prototype | Measured again with the real code |

## Evidence

**What was built for this proposal**, outside the repository, and thrown away:

- a copy of the core with the new rules, and of the storage with the new tables, in PostgreSQL 17.12
- simulations of policies and outages
- the test suite and the processes of 2B on the new tables

| Check | Size | Result |
| --- | --- | --- |
| Random workflows against the rules | 49,819 workflows, 131,078 runs, 81,259 of them recovery runs | No rule broken. Most starts of a step: 7, with 4 retries. |
| Format 1 against today's rules | 17,274 workflows, 1.4 million events | Identical |
| Rules broken on purpose | 20 | All 20 noticed |
| Simultaneous transactions: 6 workers, 2 orchestrators, people who cancel and recover | 5,271 runs, 4,011 of them recovery runs, each requested twice at once | No contradiction, no deadlock, always exactly one recovery run |
| `parked` compared with the steps in the middle of the work | 3,553 times | Never wrong |

**What it doesn't show:** the engine never ran with the new rules, and no process was killed while a step waited. The prototype had no Redis. All
numbers are from one virtual machine with 4 cores, on 2026-12-24, and compare options. They don't promise anything for other machines. The real code
gets its own tests and measurements, as listed above.
