# 0011: Retries, lost attempts and failures for good

Status: **accepted by the owner on 2026-12-25, with all twelve recommendations R-1 to R-12 and the [clarifications](#clarifications-of-the-owner) below.
Nothing of it is implemented yet.** Each of the four milestones still needs its own approval. It carries out P2-3, P2-4 and P2-7 of
[0009](0009-redis-delivery.md), which stay as they are.

## Clarifications of the owner

- **13 starts** are the most only with the default of 3 lost attempts (`ENGINE_MAX_ATTEMPTS`) and 10 retries. Another setting gives another number.
- **A stable identity of an operation proves nothing.** It helps a service to recognise a repetition. It must never be treated as proof that something
  outside happened exactly once.
- **Format 2 stays disabled** until compatibility, migration, backup and the way back were verified.
- Published workflows never change, and workflows of format 1 behave as before.
- F-24 is corrected as a piece of work of its own, before 2C.1 and not mixed with it.

**Accepted with milestone 2C.3 on 2026-12-25**, because they make the design more exact:

1. With a reason and a code, the filter finds only runs in which the **same** step has both. `deadline_exceeded` belongs to the run.
2. A review with the status `open` can't have a note.
3. A review has at most 32 KiB as JSON.
4. Saving a review doesn't lock the run, because a failed run never changes.
5. PostgreSQL keeps statistics about codes and reasons together.
6. The form warns if somebody else has changed the review meanwhile.

**Accepted with milestone 2C.4 on 2026-12-26:** the [additions for recovery runs](../reviews/phase-2c4-verification.md#what-is-more-than-the-design). The most important one corrects this
decision: engines of 2C.1 to 2C.3 don't leave recovery runs alone, so PostgreSQL refuses them.

## Context

Today every failed step ends its run at once. A service that is away for ten seconds has the same effect as a typing error in the workflow. Only lost
attempts are repeated. Whoever wants to continue a failed run has to start it from the beginning, and repeats everything that it has already done.

Seven endings have to be told apart:

| What happened | How FlowForge knows | What follows | Saved as |
| --- | --- | --- | --- |
| **Temporary failure** | The worker reports one of four codes | The step waits and is tried again, if its workflow says so | Attempt `retry_scheduled`, step `waiting` |
| **Permanent failure** | Any other code, or a workflow that allows no retry | The step has failed, and with it the run | Step `failed`, reason `permanent` or `not_in_policy` |
| **Lost attempt** | The lease ended without a report | Repeated at once, as today | Attempt `lost`, step `ready` |
| **Unknown outcome outside** | The node has effects, and nothing proves that this attempt had none | Never repeated by itself. A person decides. | Step `failed`, reason `outcome_unknown` |
| **Cancelled by a person** | A request to the API | Everything unfinished ends, waiting steps too | Run and steps `cancelled` |
| **Deadline passed** | The clock of PostgreSQL | The run ends as failed | Run `failed`, code `deadline_exceeded` |
| **Budget used up** | The limits of the policy, or the limit of lost attempts | The step has failed | Reason `retries_exhausted`, `time_exhausted` or `losses_exhausted` |

## The recommended architecture

```mermaid
flowchart LR
  client(["Client,<br/>web interface"]) --> api["<b>API</b><br/>format 2, failures,<br/>reviews, recovery runs"]
  api --> pg[("<b>PostgreSQL</b>, the only truth<br/>state waiting, time, counters,<br/>reasons, links between runs")]
  worker["<b>Worker</b><br/>executes and reports.<br/>Never sleeps for a retry."] -->|"failure and next time"| pg
  pg <-->|"wakes what is due,<br/>ends runs at their deadline"| orchestrator["<b>Active orchestrator</b>"]
  pg -->|"ready steps"| dispatcher["<b>Dispatcher</b><br/>unchanged"]
  dispatcher --> redis[("<b>Redis Streams</b><br/>unchanged, knows nothing<br/>about retries")]
  redis --> worker
```

- **No new process, no new service, no new place for data.** The worker saves the failure and the time of the next attempt, and is free again. The
  orchestrator makes the step ready when the time has come. From then on everything is as today.
- **The core decides**, and all of them use it: whether there is another attempt, when it may start, what follows from it and what a recovery run
  takes over.
- **Off by default**, twice: a node without a policy has no retries, and format 2 can't be used before a switch is opened.

## Decisions of the owner

Each question below has its alternatives, advantages, disadvantages, failures, compatibility and effort.

| | Question | Recommendation |
| --- | --- | --- |
| [R-1](#r-1-where-does-a-step-stand-until-its-next-attempt) | Where does a step stand until its next attempt? | A new state `waiting`, with the time saved in PostgreSQL |
| [R-2](#r-2-who-sets-the-policy-and-what-is-in-it) | Who sets the policy? | The workflow, for each node. Off if missing. 1 to 10 retries, full jitter, at most one hour by default. |
| [R-3](#r-3-does-a-run-get-a-deadline) | Does a run get a deadline? | An optional one, counted from its start. It ends the run as failed. |
| [R-4](#r-4-which-failures-may-be-retried) | Which failures may be retried? | Fixed by FlowForge from the code and from whether the node may be repeated. A workflow can choose among these, never beyond them. |
| [R-5](#r-5-how-are-retries-and-lost-attempts-counted) | How are retries and lost attempts counted? | Separately, and never reset. A step starts at most **retries + 3** times. |
| [R-6](#r-6-who-notices-that-a-retry-is-due) | Who notices that a retry is due? | The active orchestrator, with an index in PostgreSQL. Nothing in Redis or in memory. |
| [R-7](#r-7-do-runs-that-only-wait-count-as-in-progress) | Do runs that only wait count as in progress? | No. Otherwise 1,000 of them would stop all new runs. |
| [R-8](#r-8-what-happens-after-an-unknown-outcome) | What happens after an unknown outcome? | Never an automatic repetition. One identity for the operation across all attempts and recovery runs. |
| [R-9](#r-9-where-are-the-dead-letters) | Where are the dead letters? | In the runs and attempts that exist already. One entry for each failed run, and one small table for the work of people. |
| [R-10](#r-10-how-does-a-person-continue-a-failed-run) | How does a person continue a failed run? | With a new, linked run that takes over what succeeded. Once for each run. |
| [R-11](#r-11-how-does-the-workflow-format-change) | How does the workflow format change? | Format 2 beside format 1, behind a switch that opens after everything was updated |
| [R-12](#r-12-in-which-order-is-it-built) | In which order is it built? | F-24 first, then four milestones instead of three |

## R-1 Where does a step stand until its next attempt?

| Option | Advantages | Disadvantages |
| --- | --- | --- |
| **A. In a new state `waiting`** (recommended) | People see it. "Ready" keeps meaning "may start now", so dispatcher, claim and sweep stay as they are. Whatever comes after it stays `pending` without a new rule, because the step hasn't ended. | One more state in the core, the database, the API and the web interface, and older processes can't read it |
| B. `ready`, with a time in the future | No new state | Every query for ready steps has to remember the time: five places in the dispatcher alone. One that forgets it starts the retry too soon. Backlog, fairness and the operations API would count steps that can't start. |
| C. `running`, while the worker sleeps | Nothing to schedule | Holds a place, a thread and a lease for as long as the delay lasts. Lost when the process ends. |
| D. As a delayed message in Redis | Nobody has to look | Redis would hold something that must not be lost, against 0001 and P2-3 |
| E. As a new step or a new run for each retry | No step changes its meaning | Against "one step for each node" of 0006. Everything after it would need another source. |

- **Rules:** Waiting isn't a failure, so the run stays `running` and independent branches continue. If another step fails for good, waiting steps are
  cancelled like ready ones. All transitions are in [the state machine](../architecture/retry-state-machine.md).
- **When something fails:** Nothing is only in memory. A repeated or late event about a retry is recognised by the number of the attempt and by the
  state, as for all others.
- **Compatibility:** Today's processes set a run with such a step aside. Today's API can't even list the runs any more:
  [tested](../architecture/phase-2c-readiness.md#old-processes-and-new-data). So the state must not appear before everything is updated, see R-11.
- **Effort:** Medium. The rules are small, but each table of states in core, database, API and web changes.

## R-2 Who sets the policy, and what is in it?

| Option | Advantages | Disadvantages |
| --- | --- | --- |
| **A. The workflow, in a field `retry` of the node** (recommended) | Whoever knows the purpose of the step decides. The policy is part of the version, so a run always behaves as published. | Needs format 2 |
| B. A setting of the installation | No new format | The same rule for a payment and a report. A changed setting would change what published versions do. |
| C. The type of node | Its author knows the service | Can't be switched off, and a released type never changes |
| D. In `metadata` | No new format | `metadata` never changes how a workflow runs: 0006 |

- **Contents:** `max_retries`, first and longest delay, multiplier, jitter, a time limit and the failure codes: see [the
  policy](../architecture/retry-policy.md). `max_retries: 3` means three **additional** attempts, so four in all.
- **No endless retries:** There is no value for "unlimited". 0, −1 and more than 10 can't even be saved in a draft, nor can a time limit of more than
  a week.
- **Full jitter:** a random time between 0 and the current limit. In a simulated outage it caused the [lowest
  load](../architecture/retry-policy.md#why-full-jitter) of four strategies after the service was back, but some steps finish later.
- **When something fails:** A policy that is too short for an outage gives up too soon. The page has a
  [table](../architecture/retry-policy.md#which-outage-does-a-policy-survive) for choosing.
- **Compatibility:** Nodes without `retry` behave as today, in both formats.
- **Effort:** Small in the core. The numbers and the limits are the actual decision.

## R-3 Does a run get a deadline?

| Option | Advantages | Disadvantages |
| --- | --- | --- |
| **A. Optional, for the whole run, from its start** (recommended) | Ends a run that would come too late, however its time was used. One indexed query. | One more field and one more way for a run to end |
| B. Not in 2C | Less to build | Adding it later needs format 3. Until then, a chain of ten steps could retry for ten hours. |
| C. From the creation of the run | Includes the waiting for a free place | A run could expire before it had a chance to start |
| D. Ends as `cancelled` | No new meaning of "failed" | "Cancelled" means that a person decided. The run would be missing among the failures. |
| E. For each node | Finer | The limit of one execution and the time limit of the policy cover that already |

- **When something fails:** If no orchestrator is active at that moment, the run ends as soon as one is back. If a result arrives at the same time,
  the lock decides, as with a cancellation. Steps in progress are cut off, and **what they did outside can't be undone**.
- **Compatibility:** Only for format 2. Without the field there is no deadline, as today.
- **Effort:** Small. It works like cancelling.

## R-4 Which failures may be retried?

| Option | Advantages | Disadvantages |
| --- | --- | --- |
| **A. FlowForge decides from the code and the type of node, and the workflow chooses among what is allowed** (recommended) | One matrix that can be tested. No workflow can order a second payment. | Types of nodes have to report honestly |
| B. The handler decides in each case | Most exact | Nobody sees before publishing what will happen, and each handler would invent its own rules |
| C. The workflow may name any code | Flexible | One wrong line repeats an effect whose outcome is unknown |
| D. HTTP status codes in the policy | Familiar | Ties the format to one kind of connector |

- **Four new codes** for failures that today's nodes can't have: `dependency_unavailable`, `rate_limited`, `service_failed` and
  `authentication_failed`. The first three and `timeout` are temporary. `node_failed` can be added by the workflow. Everything else is never retried:
  [complete matrix](../architecture/retry-policy.md#which-failure-means-what).
- **Whether a node may be repeated** moves from the handler to its contract, because the API has to know it as well.
- **When something fails:** A code that wrongly promises "nothing happened outside" would let an effect happen twice. Of the codes about services only
  `dependency_unavailable`, `rate_limited` and `authentication_failed` make this promise. Every connector needs a test for it. And because a handler
  can't be interrupted, the first execution may still be running when the retry after a timeout starts. Whether a node may be repeated has to include
  that.
- **Compatibility:** Existing codes keep their meaning. Programs that read codes may see new ones.
- **Effort:** Small. Two helpers of today's tests need a type of node of their own, because they change `repeatable` in the handler.

**None of the six built-in nodes can have a temporary failure**, because they only calculate. So 2C is tested with nodes that exist in tests only, and
retries become useful with the first connectors in Phase 4. The list of failures and recovery runs are useful at once.

## R-5 How are retries and lost attempts counted?

| Option | Advantages | Disadvantages |
| --- | --- | --- |
| **A. Save the number of the attempt and the retries, derive the lost ones** (recommended) | Two numbers can't contradict each other. For existing steps the rule is exactly today's. | One has to know the formula: attempts − retries |
| B. Save three counters | Easy to read | They can contradict each other, and old rows would have to be filled |
| C. Count the rows of the attempts | No new column | Each decision would need the history, and deleting old rows would change decisions |
| D. One budget for both | Simplest | Against P2-3. Crashes of workers would use up the retries of a workflow. |
| E. New losses allowed after each retry | Survives more crashes | Up to (retries + 1) × 3 starts: 33 instead of 13 |

- **The maximum:** `max_retries` + `ENGINE_MAX_ATTEMPTS`, so 13 starts at most with the default of 3. Failures and crashes in turn can't exceed it,
  because neither counter is ever reset: [worked examples](../architecture/retry-state-machine.md#worked-examples).
- **When something fails:** The counter is saved together with the event, so a crash in between changes both or none.
- **Compatibility:** Without retries the limit stays at three starts. `ENGINE_MAX_ATTEMPTS` keeps its name, but means lost attempts from then on.
- **Effort:** Small.

## R-6 Who notices that a retry is due?

| Option | Advantages | Disadvantages |
| --- | --- | --- |
| **A. The active orchestrator asks PostgreSQL every 0.5 s**, with an index on the time (recommended) | One truth. Survives the loss of Redis and every restart without extra work. Under 0.1 ms with 100,000 waiting steps. | Up to half a second late |
| B. A sorted set in Redis | Quick | Lost with Redis, so it would have to be rebuilt from PostgreSQL. That needs A anyway. |
| C. Timers in memory | Exact | Lost with the process. Needs A after each restart. |
| D. A service of its own for scheduling | Scales by itself | One more process with its own leadership, for one short query. CLAUDE.md excludes extra services. |
| E. Workers claim waiting steps whose time has come | One write less | Two states that may start. Dispatcher, backlog and claim would have to look at the clock, and the core would need one. |

- **Time:** Only the clock of PostgreSQL counts, as for leases.
- **When something fails:** See [the table](../architecture/retry-scheduling.md#when-something-fails). If two orchestrators find the same step, one of
  them changes it.
- **Storms:** 10,000 retries that are due at once were ready after 1.7 seconds. They then go through the same backlog of 20 as all others, one turn
  for each run. **If they belong to 10,000 runs, everybody else waits for that turn**, at least 43 seconds on the test machine: see
  [fairness](../architecture/retry-scheduling.md#storms-and-fairness).
- **Compatibility:** An orchestrator of 2B wouldn't wake anything. The steps would wait for one that does.
- **Effort:** Medium. Its transaction is the first one that locks several runs. It never waits for one of them, so nothing can deadlock.

## R-7 Do runs that only wait count as in progress?

| Option | Advantages | Disadvantages |
| --- | --- | --- |
| **A. No. A flag `parked` marks them** (recommended) | An outage of one service doesn't stop all other workflows. The dispatcher skips them, too. | A saved flag that must always be right. After an outage more runs than the limit can be in progress for a while. |
| B. Yes, as today | Nothing to build | `ENGINE_MAX_ACTIVE_RUNS` is 1,000. As soon as 1,000 runs wait for a service that is down, **no new run starts in the whole installation**, for up to the whole time limit of their policies. |
| C. Raise the limit | One number | Only moves the problem. The limit protects PostgreSQL. |
| D. Work it out from the steps each time | Can't be wrong | Would look at the steps of all runs every half second |

- **When something fails:** A flag that stays set would keep a run from continuing. So the core decides it, it is saved in the same statement as the
  event, and an orchestrator checks it once after becoming active. In the prototype it was compared 3,553 times in the middle of the work and never
  wrong.
- **Compatibility:** `false` for all existing runs. The limit works as before for runs without waiting steps.
- **Effort:** Small.

## R-8 What happens after an unknown outcome?

A timeout doesn't prove that nothing happened. The payment may have been made, and only the answer got lost.

| Option | Advantages | Disadvantages |
| --- | --- | --- |
| **A. Never repeat it automatically, and give each operation one identity for good** (recommended) | Can't charge twice by itself. If a person repeats it, the provider still recognises the operation. | A person has to look |
| B. Repeat it, and trust the key of the provider | Less work for people | Many services have no such key, and keys expire: [at Stripe](https://docs.stripe.com/api/idempotent_requests) they may be removed after 24 hours, and then the same key makes a new payment |
| C. A new key for each attempt | Simple | Protects against nothing: each repetition would be a new operation |
| D. Run and node as the key, as P2-7 says for a step | Exists already | A recovery run would be a new operation for the provider. P2-7 already asks for more there. |
| E. A state `reconciling` already now | Prepared | Nothing in 2C could enter or leave it |

- **Identity:** the first run of the chain and the node. See [four identities](../architecture/retry-policy.md#four-identities).
- **When something fails:** If a person repeats an effect that had happened after all, the same key still protects, as long as the provider remembers
  it. **FlowForge doesn't promise that anything outside happens exactly once.**
- **Compatibility:** As today, a node with effects isn't repeated after a loss. New: a timeout of such a node is also marked as an unknown outcome.
- **Effort:** Small now. Asking the provider what happened comes with the first connector that can do it.

## R-9 Where are the dead letters?

| Option | Advantages | Disadvantages |
| --- | --- | --- |
| **A. In the failed runs themselves, with one table for the work of people** (recommended) | One truth, as P2-4 says. Everything that is needed exists except the reason and the status of an investigation. | The list is a query over several tables. Measured: 0.4 ms for the first page of 106,000 failures. |
| B. A table of dead letters, filled at each failure | Simple queries | The same facts twice, against P2-4 |
| C. A stream in Redis | Common | Lost with Redis |
| D. One entry for each failed **step** | Closer to the cause | A run can have several, and one that missed its deadline has none. People continue runs, not steps. |

- **When something fails:** Nothing extra is written at a failure, so nothing can get lost between two places.
- **Compatibility:** Runs that failed before 2C appear too, without a reason, because none was saved. It isn't guessed.
- **Effort:** Medium. See [the contracts](../architecture/dead-letter-management.md).

## R-10 How does a person continue a failed run?

| Option | Advantages | Disadvantages |
| --- | --- | --- |
| **A. A new run of the same version and input, linked to the old one, that takes over what succeeded** (recommended) | Nothing that ended is opened again. Confirmed effects aren't repeated. | A new state `reused`, and results that belong to another run |
| B. Open the failed run again | Simple to use | Against 0006, P2-4 and the owner's rule |
| C. A new run that repeats everything | Exists already | Repeats confirmed effects, such as payments |
| D. Like A, but copying the results | The new run is complete by itself | 100 results of 1 MiB took 2.1 to 2.6 seconds and 100 MB. A reference costs nothing. |
| E. Like A, but any number of times for one run | Flexible | Two at the same time could both repeat the same step |
| F. Like A, but with a newer version | Would help after correcting a workflow | Nobody can tell whether an old result still means the same in a changed workflow |

- **Rules:** For failed and cancelled runs, also of format 1. Once for each run. If the new run fails as well, it can be continued in turn. A step
  whose outcome is unknown must be named by the person. See [recovery runs](../architecture/dead-letter-management.md#recovery-runs).
- **When something fails:** A unique index lets only one of two simultaneous requests create the run. The other one gets the same run as its answer.
- **Compatibility:** Older processes can't read `reused` steps, so this is behind the same switch as format 2. A deletion of old runs, which doesn't
  exist yet, has to treat a chain as one unit.
- **Effort:** Large. It touches the start of a run, the loading of inputs, the API and the web interface.

**A limit to know:** if the effect of an unknown step *did* happen, the run can't be continued without repeating it, because the result that later
steps need is missing. Entering it by hand is left for the connectors.

## R-11 How does the workflow format change?

| Option | Advantages | Disadvantages |
| --- | --- | --- |
| **A. Format 2 beside format 1, and both can be written** (recommended) | Programs that send format 1 keep working. Existing versions stay what they are. | Two formats to test |
| B. Only format 2 for everything new | One format in the long run | Changes what `/api/v1` accepts. This is rule 4 in [versions](../architecture/workflow-versioning.md#migration), which would be replaced. |
| C. An optional field in format 1 | No new version | Older releases refuse unknown fields, and 0006 forbids it |
| D. Policies in a table of their own | No new format | A version would no longer say everything about what runs |

- **The switch:** `API_RETRIES_ENABLED`, off by default until 2C is accepted. While it is off, the API behaves as today: it refuses format 2 and
  creates no recovery runs. When it is on, it also asks the registry whether every worker is new enough.
- **When something fails:** If someone opens the switch too soon, old workers and orchestrators leave such runs alone and execute nothing: tested. But
  the old API and the old web interface can't show them.
- **Compatibility:** Today's code works on the new schema: 294 of 300 integration tests pass there unchanged, and the [other
  6](../architecture/phase-2c-readiness.md#todays-code-on-the-new-schema) check the schema itself. **There is no way back** once the first version of
  format 2 or the first recovery run exists, except a backup.
- **Effort:** Medium.

## R-12 In which order is it built?

| Option | Advantages | Disadvantages |
| --- | --- | --- |
| **A. Four milestones** (recommended) | Each can be reviewed on its own | One more round of approval |
| B. Three, as suggested in the order for this proposal | One round less | The third would contain the list, reviews, recovery runs, the web interface and the acceptance of everything |
| C. Four, but the list of failures and recovery runs before the retries | Useful with today's nodes, which gain nothing from retries | The basis for the connectors of Phase 4 comes later. The parts can be exchanged at any time after 2C.1. |

| Milestone | Contents |
| --- | --- |
| Before | F-24, see below |
| 2C.1 | Contracts, classification, format 2 and the rules of the states. No database. |
| 2C.2 | Saving, waiting and waking, parked runs, deadlines, crashes in between |
| 2C.3 | List of failures, attempt history, reviews |
| 2C.4 | Recovery runs, all tests and benchmarks together, acceptance, and then the switch |

[Contents and criteria of each](../architecture/phase-2c-readiness.md#milestones).

- **When something fails:** Each milestone can be corrected or stopped without touching the others. The switch stays closed until the end, so nothing
  unfinished can be used.
- **Compatibility:** Three migrations instead of one, each only with what its milestone uses. Merged ones are never changed.
- **Effort:** 2C.2 and 2C.4 are the large ones.

**F-24 was found while preparing this proposal, in the accepted code of 2B.** In a run that is constantly in use, a lost attempt can be noticed much
later than its lease ends: 4 to 11 seconds with 4 workers, and not within 26 seconds with 8. Nothing gets lost or wrong, only late. The reason is that
the orchestrator skips runs that are locked at that moment. Due retries would have the same problem. Recommended is a small correction of its own
before 2C.1: [details](../TECHNICAL_DEBT.md#f-24-p2-in-a-busy-run-a-lost-attempt-is-noticed-late).

## What changes compared with earlier decisions

| Before | With this decision | Why |
| --- | --- | --- |
| 0006: a failed step fails the run | A step that failed **for good** does | A temporary failure with another try isn't the end of the step |
| 0008: a failed step isn't repeated | Only if its workflow says so | That was announced there for Phase 2 |
| 0008: three starts at most | Three **lost** attempts at most, plus the retries | P2-3 asks for separate counters |
| 0007: every run has a key | A recovery run has the link to its original instead | The link is already unique |
| [Transactions](../architecture/transaction-boundaries.md#when-several-transactions-lock) lock one run, never two | Waking locks up to 100, and never waits for one of them | One transaction for each run was 19 times slower |
| Versions, rule 4: save new workflows in the new format only | Both can be written | See R-11 |

## What stays

| Decision | How this proposal keeps it |
| --- | --- |
| 0001, 0009: PostgreSQL holds the truth, Redis only delivers | Times, counters and reasons are in PostgreSQL only. A due step is delivered like any other. No new message, no new stream. |
| 0002: a result counts only from the current attempt | Unchanged. After a retry the earlier attempt is never the current one again. |
| 0003: the row of the step records its dispatch | `dispatched_at` is empty when a waiting step becomes ready |
| 0004: the rules are pure | The core decides from the state, the elapsed time and a random number that it is given. It has no clock and no chance of its own. |
| 0005, 0010: one orchestrator works, two do no harm | Waking and deadlines are decided under the lock on the run |
| 0006: a step has one accepted outcome. Nothing leaves a terminal state. | A retry happens before the step has ended. A recovery run is a new run. |
| 0007: published versions never change | Policies are part of the version. Reviews are in a table of their own. |
| 0008: the attempt number decides which result counts | Each retry gets the next number |
| 0008: what has effects is never repeated after a loss | The same, and now also after a timeout and other unclear failures |
| 0010: the registry decides nothing about steps | It is only asked before publishing |

## What is guaranteed, and what isn't

| Guaranteed | Because |
| --- | --- |
| A saved retry survives the loss of Redis and the end of any process | It is only in PostgreSQL, and a query finds it |
| A failure is either saved completely, with its retry or its final reason, or the attempt counts as lost. Never both, never neither. | One statement, and the lease |
| A step starts at most `max_retries` + 3 times, whatever happens in between | Both counters only grow |
| Each attempt starts once, and a step has one accepted result | The number of the attempt, checked under the lock on the run |
| FlowForge never repeats by itself what may have had an effect that must not happen twice | The [classification](../architecture/retry-policy.md#which-failure-means-what), and no repetition after a loss |
| A recovery run doesn't execute again what succeeded | Those steps are `reused`, and nothing leaves that state |
| What has ended never changes | Terminal states. A person continues in a new run. |

**Not guaranteed:**

- **That something outside happens exactly once.** If a type of node wrongly says that it may be repeated, or that nothing happened, its effect can
  happen twice.
- **That a retry starts exactly at its time.** By the clock of PostgreSQL it is never too early. It is up to half a second late, and later if all
  places are taken or no orchestrator is active.
- **That a run ends exactly at its deadline**, for the same reason. What a node does outside at that moment isn't undone.

## How the proposal was checked

With a throwaway prototype that isn't part of the repository. Numbers and limits are in [the
evidence](../architecture/phase-2c-readiness.md#evidence):

- 49,819 random workflows with failures, crashes, cancellations, deadlines and chains of recovery runs. After each step the rules that must always
  hold were checked, such as "no possible effect is repeated" and "the run can still end". None was broken.
- Workflows without policies behave exactly as today: 1.4 million events with the same results.
- 20 rules were broken on purpose, and each time the check noticed it.
- 5,271 runs with real simultaneous transactions in PostgreSQL, 4,011 of them recovery runs that were each requested twice at once.

This found errors in earlier drafts: a deadlock between a request for recovery and the orchestrator, and recovery runs that couldn't be continued
after a cancellation. **It doesn't prove the implementation**, which gets its own tests with real processes.

## Consequences

- A run can take longer than before, up to the time limits of its policies. Whoever needs an answer in time sets a deadline.
- People get a list of what failed, with the reason and the way to continue. Somebody has to look at it.
- Types of nodes promise more: whether they may be repeated, and which failures are temporary. A wrong promise can repeat an effect.
- After the first use there is no way back to 2B without a backup.
- Each ordinary step costs about 2 % more time in PostgreSQL, close to what can be measured.

## Not part of 2C

Real connectors, limits for each service, waiting as long as a service asks for (`Retry-After` is prepared, but nothing sends it yet), asking a
provider what happened, entering results by hand, recovery with another version, a time limit for each node, and schedules (2E).
