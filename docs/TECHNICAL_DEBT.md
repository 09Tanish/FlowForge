# Technical debt

Open findings with their evidence. An entry leaves this list only when it is corrected and a test or a
check proves it. Permanent limits of the current design are in [known issues](KNOWN_ISSUES.md).

F-01 to F-06 are corrected: see [Phase 0 acceptance](acceptance/phase-0-acceptance.md). Later corrections are
listed at the end. Full details of F-07
to F-14 are in the
[defect register](https://github.com/09Tanish/FlowForge/blob/b5335dd6af887a01ea56242656fded77b99c9a38/docs/reviews/phase-0-defect-register.md)
on the audit branch.

## What has to be done when

Accepted on 2026-12-27 with [decision 0013](decisions/0013-observability-and-reliability.md). The order changes nothing about the findings: **all of them stay open.**

| Before | Finding | Why then |
| --- | --- | --- |
| **2D is accepted** | A worker waits for a locked run with everything it has received | [Measured again](benchmarks/phase-2d-baseline.md#one-locked-run-beside-small-ones): the largest known delay for work that has nothing to do with it. **Four trial corrections failed**, so milestone 2D.3 begins with a design. |
| **2D is accepted** | Throughput of one large run | A **decision with numbers**, not surely a correction: P2-9 asks for it. Milestone 2D.3. |
| **2D is accepted** | The limit of connections isn't checked | Limits are the subject of 2D.4 |
| **2D is accepted** | F-10, first readiness check takes 4 seconds | Monitoring relies on this check. Small. |
| **2D is accepted** | Redis has no limit for its memory. Found on 2026-12-27 in `docker-compose.yml`. The output of the containers has one since 2D.1. | Tests of 8 hours can fill a disk |
| **The switch for retries is opened** | Backup isn't automated and was only rehearsed | [Conditions](architecture/backup-restoration.md#before-api_retries_enabled-may-be-opened) |
| **2E** | F-12, first half: `tests/e2e` isn't linted | Cheap, and 2E adds such tests |
| **2E** | A run that can't be read is tried every minute, visible only in the log | Schedules would create many of them unnoticed. The new timeline can show it. |
| **Several people use it** | Policy for retention, sensitive data and credentials | The owner's condition since decision 0007. **Credentials are needed even earlier, with the first connector of Phase 4.** |
| **Several people use it** | No sign-in, `/docs` is public, large requests aren't limited, weak passwords are accepted, nobody knows who confirmed something | All need Phase 5. Until then every port stays on `127.0.0.1`. |
| **Several people use it** | F-11, unusual status becomes 500 | Harmless, but misleads others who use the API |
| **Several people use it** | `main` isn't protected | A setting for the owner, possible at any time |
| **Production** | **F-16, vulnerabilities in the images**, one of them critical | None in our dependencies, and nothing is reachable from outside. The list is from 2026-12-22 and has to be made again. |
| **Production** | F-12, second half: dependencies aren't audited. Actions are pinned by tag. | Supply chain |
| **Production** | Handlers can't be stopped, foreign code isn't isolated | Before the connectors of Phase 4, so earlier than production |
| **Production** | Windows never tried, no review by another person | The review is worth more the earlier it comes |

Deferred, each with its reason:

| Finding | Why it can wait |
| --- | --- |
| F-14, `AGENTS.md` appears during development | Disturbs nobody but the developer, isn't tracked |
| The core copies the state for each event | 0.1 ms for 10,000 steps. The lock on the run limits long before. |
| One worker reaches only about 110 to 120 steps per second | More workers help, until the [machine is full](architecture/capacity-planning.md#what-limits-first) |
| All types of nodes share one stream | Matters only with groups of workers that differ for good |
| Runs with several steps after a storm of retries | Decided in [0012](decisions/0012-fairness-after-an-outage.md): not before Phase 5 |
| Names in the list of failures, 0.8 s for recovering 10,000 steps, `/operations` beside 100,000 steps | Measured, rare, nobody else waits. The metrics don't use that query. |
| `Retry-After`, entering a result by hand, which outputs a node wanted to send | Belong to the connectors of Phase 4 |
| Deleting a chain of runs as a whole | Part of the policy for retention |
| API types copied by hand, `"schema_version": true`, late result logged as an error | No wrong result |

## Needed at a fixed point

| ID | Severity | Finding | Correct before |
| --- | --- | --- | --- |
| – | Owner's requirement | No approved policy for retention, sensitive data and credentials | **Several people use FlowForge** |

### Retention, sensitive data and credentials

The owner accepted [decision 0007](decisions/0007-persistence.md) under this condition: keeping everything for good is
fine for local development, but a policy has to be approved **before a deployment for several users**. It has to answer:

- **Retention:** how long runs, their data and events are kept. Nothing deletes them today. One run of 10,000 steps
  leaves about 50,000 rows.
- **Removal of sensitive data:** how a secret gets out of a published version, which a trigger protects, and out of
  inputs and outputs. Today an administrator has to disable the trigger by hand. Backups are part of the question.
- **Credentials:** workflows must refer to a credential instead of containing it. FlowForge has no store for them
  and can't recognise a secret in settings. Until then no node type may need one.
- **Who may see the data:** anyone who can reach the API can read inputs and outputs.

## Correct when the area is next changed

| ID | Severity | Finding | Where |
| --- | --- | --- | --- |
| F-10 | P3 | The first readiness check can take 4 seconds against a limit of 2 | `health.py` |
| F-11 | P3 | An `HTTPException` with a non-standard status becomes a 500 | `errors.py` |
| F-12 | P3 | CI doesn't lint `tests/e2e` or audit dependencies. Logs of failed integration runs are saved since Phase 1C.2. | `ci.yml` |
| F-14 | P3 | `npm run dev` creates an untracked `AGENTS.md` | `next.config.ts` |
| F-16 | P3 | The container images contain packages with known vulnerabilities | Dockerfiles, `docker-compose.yml` |

### F-16 Known vulnerabilities in the container images

Scanned on 2026-12-22 with Trivy 0.77.0. The numbers count distinct vulnerabilities.

| Image | Critical | High | Where they are |
| --- | --- | --- | --- |
| API | 0 | 21 | 16 in Debian packages, none with a fix yet. 5 in libraries bundled with `pip`. |
| Web | 0 | 24 | 1 in Alpine. 23 in packages bundled with `npm`. |
| PostgreSQL 17.12 | 1 | 30 | 1 high in Alpine, the rest in `gosu`, a start-up helper: CVE-2025-68121 is the critical one |
| Redis 8.12.2 | 0 | 3 | Alpine |

- **None is in a FlowForge dependency.** The running API and web server use neither `pip` nor `npm`.
- **Not checked:** whether each one can be exploited here. The ports are bound to `127.0.0.1`.
- The engine image uses the same Python image as the API. It hasn't been scanned separately.
- **Correction:** Remove `pip` and `npm` from the final images, update the base images, and add a scan to
  CI. Required before any deployment.

## Not verified

- Windows and Docker Desktop have never been tried.
- No person or session other than the author has reviewed the code.

## Planned improvements

- **The core copies the state of all steps for every event.** Measured at 0.1 ms for 10,000 steps, so a whole
  run grows faster than its size. Change it only if larger workflows are needed.
- **Steps of one run wait for the lock on it**, which limits one large run to about 120 steps per second. Saving several events together would shorten it by
  a third, and is [described](decisions/0010-distributed-workers.md#alternatives) but not built. Measured again in milestone 2D (P2-9).
- **A handler can't be stopped when its time is over**, because Python can't end a thread. Since the final audit the
  consequences are [limited](architecture/node-execution.md#what-can-be-interrupted). Before node types wait for
  other services, in Phase 4, they need the [boundary](architecture/phase-2-readiness.md#isolation-of-connectors-and-foreign-code)
  that is proposed.
- **A run that can't be read is tried again every minute**, until it is cancelled. Only the log shows it. The interface
  could say so.
- **A late result of the last allowed attempt is logged as an error**, although it is ignored correctly.
- **One worker executes at most about 120 steps per second**, because Python uses one processor for each process. More workers help.
- **A worker waits for a locked run with everything it has received.** If somebody keeps a run locked, the claim of one of its steps waits up to 10 seconds, and up to three
  other steps that this worker has received wait too: up to 8.5 seconds [in the measurements](benchmarks/f24-recovery.md#beside-a-run-that-stays-locked), and 8.4 in 2B. The
  rules of F-24 would fit here. [Measured again](benchmarks/phase-2c2.md#beside-a-run-that-stays-locked) in 2C.2, which didn't change it: up to 8.7.
- **The list of failures reads the names of steps from the complete workflow**, about 26 ms for each different one of 10,000 steps
  ([measured](benchmarks/phase-2c3.md#names-of-steps)). If such workflows become usual, save name and type with the step.
- **All types of nodes share one stream.** A worker that doesn't know a type leaves the step to others, which takes 10 seconds each time. Enough for updates,
  not for groups of workers that differ for good. See [decision 0010](decisions/0010-distributed-workers.md#alternatives).
- **The limit of connections isn't checked.** Whoever starts more workers than PostgreSQL has connections for sees `TooManyConnectionsError` in the log. A
  shared pool in front of PostgreSQL would need a direct connection for the leadership.
- **A request can fail with 503 in the few milliseconds after PostgreSQL has ended its connection**, such as at a restart, although a new connection would work. The driver has the message then but not yet the end, so
  `_check_connection` still calls the connection open. 66 of 300 requests in a test made for it, already in the release before 2D.1: [report](reviews/phase-2d1-acceptance-report.md#one-failure-and-its-reason). Nothing is lost, and the next request works.
  Found in 2D.1, proposed for 2D.4.
- **How a worker ended is almost never seen in the metrics.** `flowforge_worker_ends_total` for `stopped` and `stuck` is counted by the worker itself, whose port closes a moment later. No alert may rely
  on it. A new `process_start_time_seconds` shows a restart, and the log and the registry say why. Found in 2D.1.
- **`flowforge_dependency_up{dependency="postgres"}` can be 0 for a moment without an outage**, if a transaction reaches its time limit during a statement, such as one that waits for a long lock. Waiting for a full pool alone doesn't count. Alerts have to wait a few minutes. Found in 2D.1.
- **The numbers of `flowforge_db_server_*` need the right `pg_read_all_stats`.** The user of the Compose file has it. Another one would only see its own connections, and the numbers would be too low without saying so. Found in 2D.1.
- **Prometheus forgets a container that is gone** instead of showing it as down. The alerts of 2D.4 have to compare the number of processes with the expected one.
- **After their retry, runs are ordinary ones.** If many of them have several steps left, a new run waits for one turn of up to 1,000 active runs for each of its steps. With 3,000 such runs, a small new run took 7 to 8 seconds. See the
  [measurement](benchmarks/phase-2c5.md#runs-with-several-steps). Fairness between workflows or people would need weights: [option H](decisions/0012-fairness-after-an-outage.md#options), not before Phase 5.
- **A handler can't say when a service wants to be asked again** (`Retry-After`). The rule in the core accepts such a time, but nothing passes it on. The
  first connector in Phase 4 needs it.
- **A recovery needs what a step sent, and nobody can enter it by hand.** If something outside did happen but its result was lost, the run can't be continued. That
  belongs to the connectors of Phase 4: see [recovery safety](architecture/recovery-safety.md#if-it-did-happen).
- **FlowForge doesn't save which outputs a node wanted to send.** So a node that sent nothing can't be told from a lost result, if the run ended before its successors were decided. Then
  continuing is refused, which is safe. One missing output of several wouldn't be noticed: see [linked recovery](architecture/linked-recovery.md#when-a-result-may-be-reused).
- **Saving a recovery of 10,000 steps is one transaction of about 0.8 seconds**, longer than the 100 ms that other transactions keep to. It locks nothing that others wait for, except archiving
  the workflow and another request for the same run: [measured](benchmarks/phase-2c4.md#size-of-the-run).
- **Neither who confirmed a step in doubt nor what was confirmed is saved.** It needs the sign-in of Phase 5.
- **Deleting old runs has to treat a chain as one unit.** The foreign keys refuse anything else: see [lineage](architecture/recovery-lineage.md#deleting-old-runs).
- **`GET /operations` takes about 50 ms beside 100,000 waiting steps**, 4 ms without any, because it counts them. Enough for a person who looks. The
  metrics ask with a [query of their own](architecture/metrics.md).
- **`"schema_version": true` counts as 1**, since Phase 1. It is saved as 1 and does no harm: see [versions](architecture/workflow-versioning.md#migration).
- **Nothing limits simultaneous large requests.** Several bodies of 10 MiB at once need a lot of memory.
  Phase 5, before anyone else can reach the API.
- **API types are copied by hand** into the frontend. Generate them once there are more endpoints.
- **`main` isn't protected.** Requiring the eight CI jobs is a repository setting for the owner.
- **Production accepts one-character passwords** and `localhost` origins. Phase 5.
- **`/docs` is public** and loads scripts from a CDN. Phase 5.
- **GitHub Actions are pinned by tag**, not by commit. Phase 5.

## Corrected before milestone 2C.1

### F-24 (P2) In a busy run, a lost attempt is noticed late

Found on 2026-12-24 while preparing milestone 2C, in the accepted code of 2B. The statement was the same since Phase 1. **Nothing got lost or was
executed wrongly.** Only the repetition came later than it should.

- **Reproduced before the correction** on 2026-12-25, with the real processes and one run of 4,000 parallel steps. Seconds from the end of the lease
  until the loss was saved:

  | Workers | Median, before and after | P95 | P99 | Longest |
  | --- | --- | --- | --- | --- |
  | 1 | 38.76 → 0.24 | 49.40 → 0.49 | 51.63 → 0.52 | 52.58 → 0.59 |
  | 2 | 34.96 → 0.24 | 43.48 → 0.52 | 44.66 → 0.56 | 45.27 → 0.59 |
  | 4 | 37.40 → 0.29 | 46.58 → 0.53 | 48.52 → 0.55 | 49.26 → 0.59 |
  | 8 | 39.09 → 0.34 | 51.74 → 0.64 | 55.25 → 0.74 | 56.04 → 0.80 |

- **Reason:** the orchestrator only looked whether the run is free (`SKIP LOCKED`). Workers wait in a queue for a busy run, and it never joined that
  queue.
- **Correction:** it queues too, for one run at a time, with a limit of 1 second and then 2.5, in a loop of its own. With the lock it looks again, and
  ends all lost attempts of the run.
- **Proof:** `test_engine_contention.py` and `test_distributed_contention.py`. On the unchanged engine, all 33 tests fail.
- Details, other ways to correct it, and what remains: [review](reviews/f24-lock-starvation.md) and [benchmark](benchmarks/f24-recovery.md).

## Corrected in milestone 2B

These stood under the planned improvements. The numbers are from the [benchmark](benchmarks/phase-2b.md), all measured on the same machine on the same day.

| Finding | Correction | Proof |
| --- | --- | --- |
| Several engines on one large run were slower than one | A process [catches up](architecture/execution-engine.md#the-cache) from the events instead of loading everything, and saves an event with one statement | 1,000 parallel steps with 1 and 4 engines: 66 and 32 steps per second before, 118 and 112 after. `test_a_remembered_state_catches_up_from_the_events` |
| Every engine process had a dispatcher | [One is active](architecture/dispatcher-ownership.md) | `test_distributed_leadership.py` |
| Between processes nothing woke the dispatcher | Workers send a signal through Redis | `test_a_signal_wakes_the_dispatcher_of_another_process` |
| Nothing limited the runs in progress | `ENGINE_MAX_ACTIVE_RUNS` | `test_no_more_runs_than_allowed_are_active` |
| A step was sent without knowing how many workers there are | Measured: the default is enough for 32 places. It is refilled when half of it was claimed. | [Backlog](benchmarks/phase-2b.md#the-backlog) |
| A lost attempt was repeated if the orchestrator didn't know the type of node | It fails with `outcome_unknown` | `test_an_orchestrator_that_does_not_know_the_node_does_not_repeat_it` |
| F-23 (P2), found while measuring: a process that froze in the middle of a transaction kept its locks. Everybody who needed the same run waited, for as long as the process stood still. Since Phase 1. | PostgreSQL [ends such a transaction](architecture/transaction-boundaries.md#when-a-transaction-doesnt-end) after 10 seconds | `test_a_process_that_freezes_with_locks_does_not_stop_the_others`, all 3 cases failed before |
| Each transaction began with three more round trips, to see whether the connection still works | The pool looks at the state of the connection | `test_a_connection_that_ended_is_replaced`, `test_a_restart_between_requests_goes_unnoticed` |

## Corrected in milestone 2A

### F-17 (P2) Redis commands retried for far longer than the configured limit

- **Reproduced before the correction** on 2026-12-23, with `DEPENDENCY_TIMEOUT_SECONDS` at 2:

| Redis | Before | After |
| --- | --- | --- |
| Accepts connections and never answers | 25.7 seconds, 11 connections | **2.0 seconds, 1 connection** |
| Nothing listens on the port | 3.0 seconds | **Less than 0.01 seconds** |
| A blocking read of 2 seconds, frozen server | No limit of its own existed | **4.0 seconds, 1 connection** |

- **Correction:** `packages/shared/flowforge_shared/redis.py`. The client repeats nothing. One limit covers everything a command
  does. Blocking reads have a client of their own with a longer limit. See
  [the connection](architecture/redis-delivery.md#the-connection).
- **Proof:** `packages/shared/tests/test_redis.py` and `tests/integration/test_delivery_connection.py`, with the times as
  assertions, and that a write without an answer is sent only once. In `apps/api/tests/test_failures.py` a workaround for this
  finding was removed.

## Corrected in the final audit of Phase 1

| ID | Finding | Correction | Proof |
| --- | --- | --- | --- |
| F-19 (P2) | A run couldn't be cancelled if this release lacks one of its node types | The core cancels without a definition | `test_engine_cancellation.py`, 6 of its 7 tests failed before |
| F-20 (P2) | Handlers that hang used up the shared threads, so other steps failed without having started, and the engine couldn't stop | A thread for each handler, a limit that includes abandoned ones, and a restart if all are stuck | `test_engine_resources.py` |
| F-21 (P2) | One valid `core.map_fields` step could take 20 seconds and 400 MiB | The size is checked field by field | `test_repeating_a_large_value_is_refused_quickly` |
| F-22 (P2) | Many runs that can't continue delayed all the others, by up to 5 seconds each | They are set aside without a pause | `test_many_unusable_runs_do_not_delay_the_others` |
| F-18 (P3) | An accepted run input could be larger once it is stored, and then fail in the first step | The API measures the stored form | `test_an_input_that_grows_when_it_is_stored_is_refused` |

Details are in the [audit](reviews/phase-1-final-audit.md).

## Corrected in Phase 1C.2

| Finding | Correction | Proof |
| --- | --- | --- |
| Every event read the state of the whole run | The engine remembers it and checks the number of the last event | [Benchmark](benchmarks/phase-1c-engine.md). `test_the_state_is_remembered_with_parallel_steps` counts the loads. `test_cancelling_at_any_moment` changes runs behind its back. |
| The filter `state` had no index | `ix_runs_state_created_at_id` | Migration `0003` |
| Fixed ports for integration tests | `TEST_SLOT` | The suites were run side by side |

## Corrected since Phase 0 was accepted

| ID | Finding | Proof |
| --- | --- | --- |
| F-07 | Contradictory explanation when only readiness fails | `doesn't contradict itself when only the readiness check fails` in `app.test.tsx` |
| F-08 | An old poll could overwrite a newer result | `never lets an old answer replace a newer one` in `polling.test.ts` |
| F-09 | Concurrent migrations weren't locked | `test_simultaneous_upgrades_wait_for_each_other`, three upgrades with a real table |
| F-13 | The testing guide left out two type checks, and used `&&` | The guide lists every check that CI runs, one command per block. Not tried on Windows. |
| F-15 | Errors in background work reached the log with their message | `test_failed_background_work_is_logged_without_its_message`, for tasks, callbacks, threads and destructors |
