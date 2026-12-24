# Technical debt

Open findings with their evidence. An entry leaves this list only when it is corrected and a test or a
check proves it. Permanent limits of the current design are in [known issues](KNOWN_ISSUES.md).

F-01 to F-06 are corrected: see [Phase 0 acceptance](acceptance/phase-0-acceptance.md). Later corrections are
listed at the end. Full details of F-07
to F-14 are in the
[defect register](https://github.com/09Tanish/FlowForge/blob/b5335dd6af887a01ea56242656fded77b99c9a38/docs/reviews/phase-0-defect-register.md)
on the audit branch.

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
- **Each step costs about 16 statements and 25 to 30 ms**, nearly all of it for saving. Steps of one run also wait for the lock
  on it. Milestones 2B and 2D measure this with several workers. See the [benchmark](benchmarks/phase-1c-engine.md).
- **A handler can't be stopped when its time is over**, because Python can't end a thread. Since the final audit the
  consequences are [limited](architecture/node-execution.md#what-can-be-interrupted). Before node types wait for
  other services, in Phase 4, they need the [boundary](architecture/phase-2-readiness.md#isolation-of-connectors-and-foreign-code)
  that is proposed.
- **A run that can't be read is tried again every minute**, until it is cancelled. Only the log shows it. The interface
  could say so.
- **A late result of the last allowed attempt is logged as an error**, although it is ignored correctly.
- **One engine process executes at most about 60 steps per second, and one large run about 50.** See the
  [benchmark](benchmarks/phase-2a.md).
- **Several engines on one large run are slower than one**: 53 steps per second with one, about 28 with two and 22 with four. Phase 1
  stayed at 40. Each engine loads the whole state again after a change by another one, while it holds the lock. **First task for
  milestone 2B**: see the [benchmark](benchmarks/phase-2a.md#several-engines).
- **Between processes nothing wakes the dispatcher.** With several engines it notices a step that another one made ready after up to
  0.5 seconds. Milestone 2B has to decide how workers tell it.
- **Every engine process has a dispatcher.** Several of them send copies, which are refused. Milestone 2B should let only one be
  active.
- **A step is sent as soon as Redis has room**, without knowing how many workers there are. The backlog is a setting. 2B.
- **Nothing limits the runs in progress.** Thousands of pending runs are all started. 2B.
- **Nothing limits simultaneous large requests.** Several bodies of 10 MiB at once need a lot of memory.
  Phase 5, before anyone else can reach the API.
- **API types are copied by hand** into the frontend. Generate them once there are more endpoints.
- **`main` isn't protected.** Requiring the six CI jobs is a repository setting for the owner.
- **Production accepts one-character passwords** and `localhost` origins. Phase 5.
- **`/docs` is public** and loads scripts from a CDN. Phase 5.
- **GitHub Actions are pinned by tag**, not by commit. Phase 5.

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
