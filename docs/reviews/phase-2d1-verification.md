# Phase 2D.1: verification

Date: 2026-12-27. Milestone 2D.1 of [decision 0013](../decisions/0013-observability-and-reliability.md): metrics. Reviewed: `8966341..33efc24`, then what was merged up to `7079d17`. The corrections of this
review are on top of that.

> **Every finding is corrected, or documented and accepted.** What was missing at the end of the first round exists now: the [cost](../benchmarks/phase-2d1.md) is below 5 %, and M-5 and M-6 are corrected. One failure of an older test
> [isn't explained](#one-failure-without-an-explanation). The complete results are in the [acceptance report](phase-2d1-acceptance-report.md).

> **Limit on independence.** The reviewer wrote none of the code, but is the same AI as its authors. No other person has reviewed it.

## In short

| | |
| --- | --- |
| **Most serious** | M-1: whoever reached the port could stop the work of a process. M-2: a standby reported an outage of PostgreSQL for ever. Both corrected. |
| **Corrected here** | M-1 to M-4, with tests |
| **Corrected or documented by the lead afterwards** | M-5 to M-13. None lost or changed a run. |
| **Without `METRICS_PORT`** | The API contract is byte for byte the same. One query has one more column: M-10. |

## Findings

Severity: **high** harms the work or makes an alert useless, **medium** is a number that is wrong in a realistic case, **low** is everything else. Lines are those of this branch.

| | Severity | Finding | Where | Status |
| --- | --- | --- | --- | --- |
| **M-1** | High | **The port had threads without a limit.** 1,500 connections that never finish their request, and send a byte every 3 seconds, took all 1,024 files of the process: 1,019 threads, a full core, and `Too many open files` for every new connection of the real work. The limit of 5 seconds counts from the last byte, so it didn't help. | `metrics.py`, `_serve` | Corrected, `48cce59`: 50 readers at most, others are hung up on. The same attack: 52 threads, no CPU, new connections work. |
| **M-2** | High | **A standby showed an old outage for ever.** An active orchestrator that lost PostgreSQL while it was busy, and then became a standby, kept `flowforge_dependency_up{dependency="postgres"} 0`, also 20 seconds after everything worked again. A standby doesn't use the pool, so nothing ever corrected it. Seen in 2 of 2 tries. | `database.py`, `OwnConnection` | Corrected, `39be98f`. The lead had corrected it at the same time in `db6ff21`: see M-3. |
| **M-3** | Medium | The correction in `db6ff21` also took the closing of a connection for an answer. Closing one that is dead succeeds at once. So in the middle of an outage it showed 1, and counted an outage as ended. | `database.py`, `_as_os_error` | Corrected, `054c44f` |
| **M-4** | Medium | **Being slow or busy was reported as an outage**, in two cases: PostgreSQL ends a statement after `statement_timeout` (57014), as it does with a slow snapshot, and a transaction that only waited for a free connection. | `database.py`, `transaction` and `_notice` | Corrected, `2737891`. What remains is [below](#a-time-limit-isnt-an-outage). |
| **M-5** | Medium | **Cancelling starts work in the background without a limit.** Each cancelled run asks PostgreSQL for the types of its steps, on the pool of the API or the orchestrator, for 2 seconds at most including the wait for a connection. With 150 cancellations at once of runs with 900 steps, 18 of these waited at the same time. In 2 of 5 tries, 3,600 to 4,500 steps were counted as `other` instead of their type. Outages that didn't exist were counted in 2 of 2 tries before the correction of M-4, and in 1 of 3 after it. | `runs.py:827` | Corrected by the lead: one run after another in each process, and up to 10 seconds. Test: `test_very_many_cancellations_leave_the_connections_to_others`. |
| **M-6** | Medium | **Two numbers can be old without saying so.** Sizes of tables and `flowforge_failures_open` are asked every 5 minutes. If that fails, the old value stays, and `flowforge_snapshot_age_seconds` doesn't notice. Shown with a failing query: the value remained, the age was 0.002 s. `metrics.md` promises the opposite in rule 6. After one failure the next try is 5 minutes later. | `snapshot.py:162` | Corrected by the lead: the value disappears, and the next try comes after 15 seconds. Test: `test_what_is_asked_rarely_is_never_shown_when_it_is_old`. |
| **M-7** | Low | A commit whose answer is lost counts as `failed`, and its events aren't counted, although PostgreSQL has saved them. Shown by losing the answer: one row saved, nothing counted. The step or run is right, the metric misses it, also without a crash of the process. The documents only name the crash. | `metrics.py`, `Unit` | Documented in [metrics](../architecture/metrics.md#what-to-know-about-the-numbers) |
| **M-8** | Low | The snapshot borrows one of three connections of the orchestrator, for up to a second for each query. Decision 0013 says that it *never* delays the real work. With a snapshot that held a connection nearly all the time, none of 1,724 checkouts took over 0.1 s, so this is about the word and not about a problem seen. | `snapshot.py`, `_ask` | Documented in [metrics](../architecture/metrics.md#what-to-know-about-the-numbers) |
| **M-9** | Low | Ending the port takes up to a second (0.2 to 0.5 measured) after everything else has ended. The sums in `graceful-shutdown.md` (16 and 12.6 seconds) and the "6 seconds" in `docker-compose.yml` don't have it. 17 is still below 20. | `metrics.py:500` | Documented in [graceful shutdown](../architecture/graceful-shutdown.md) |
| **M-10** | Low | The search of the dispatcher has one more column, `waited`, also without `METRICS_PORT`. The contract allows cheap exceptions, but the rule "every call returns at once" doesn't mention it. | `dispatcher.py:42` | Accepted, and written down in [metrics](../architecture/metrics.md#rules) |
| **M-11** | Low | The time of `dispatch` is too long by the wait for a connection, because the clock is read before it. | `dispatcher.py:189` | Corrected by the lead: the clock is read after the connection was received |
| **M-12** | Low | The lock on a run is measured only where somebody queues for it. The usual ways of `wake`, `start` and `expire` skip runs in use, so they never appear, and neither does the time for which they hold the lock. `failed` transactions include claims that were refused on purpose, so "`failed` grows" isn't an alarm by itself. | `metrics.py`, `locking` | Documented in [metrics](../architecture/metrics.md#what-to-know-about-the-numbers) |
| **M-13** | Low | The status says that every job of the CI ran locally, and links to `docs/benchmarks/phase-2d1.md`. That file doesn't exist in this branch, and this review found no record of the jobs. `orchestrator.py:434` builds the type of a node by hand, although `node_type` in `runs.py` does the same. | `PROJECT_STATUS.md` | Corrected by the lead: one `node_type`, the benchmark exists, and the jobs are listed in the [acceptance report](phase-2d1-acceptance-report.md) |

Known already, and confirmed: `flowforge_worker_ends_total` for `stopped` and `stuck` is almost never seen. An idle worker showed it for 0.04 seconds before its port closed. It is in [`TECHNICAL_DEBT.md`](../TECHNICAL_DEBT.md).

### A time limit isn't an outage

The question was whether it is acceptable that a full pool looks like an outage. **It isn't necessary, and a small correction existed.** If the time ends before the first statement, the transaction has only
waited in this process and says nothing. Those who have the connections know whether PostgreSQL answers. A connection that can't be made has a limit of its own, which still counts.

What remains can't be told apart: a **statement** that reaches the limit may wait for a long lock or for a server that is gone. It counts as an outage until the next transaction. The check of `/ready` also
still says so with a full pool, as its answer does. An alert has to wait, as the catalogue plans it.

## Second round: the corrections and the grouping

Date: 2026-12-28. The same reviewer read `7079d17..a01c845`, without running anything, because a benchmark was running. **Nothing found that harms the work, loses or doubles a number for good, or can
deadlock.** M-5, M-6 and M-11 are corrected, and so is the code of M-13. New, all of low severity unless it says something else:

| | Finding | Status |
| --- | --- | --- |
| **C-1** | The queue of cancelled runs whose steps still have to be counted has no limit, and the end of the process loses all of it. | Documented in [metrics](../architecture/metrics.md#what-to-know-about-the-numbers) |
| **C-2** | This counting can still open a connection to PostgreSQL after the pool was closed. | Accepted at first, because the connection ends with the process. Then the older tests found it, with metrics forced on: 7 times a connection was left at the end. Corrected: the counting ends before the pool closes. Test: `test_counting_opens_no_connection_after_the_end`. |
| **C-3** | After the correction of M-6, a rare query that always fails was asked every 15 seconds and not every 5 minutes. With very many failed runs that is up to a second of work each time. | Corrected: every 60 seconds. Test: `test_what_is_rare_stays_rare_when_it_fails`. |
| **C-4** | "An answer always has all of them" wasn't quite true: one number may be on its way at that moment. | Corrected in the document |
| **C-5** | A wrong label is logged when the numbers are entered, so the log doesn't show the caller any more. It still names the metric. | Accepted |
| **B-1** | Medium. In the first series of the API nobody ever read the metrics, because each part was shorter than the 7.5 seconds until the first reader comes. The document didn't say so. | Corrected in the [benchmark](../benchmarks/phase-2d1.md). The series never counted. |
| **B-2** | Medium. The cost of the new code with metrics switched off, which is the default, wasn't reported. | Measured and [reported](../benchmarks/phase-2d1.md#what-the-new-code-costs-while-the-metrics-are-switched-off). 0 to 4 %, and the intervals of the API are wide. |
| **B-3** | Which variant goes first may matter for `POST`, one at a time. | Reported beside the result. The rule wasn't changed for it. |
| **B-4** | "Every run succeeded" is always true, because a failed one ends the benchmark. | Corrected in the document |
| **B-5** | The description of the machine, the raw results and some explanations were missing. | Corrected |

## How to reproduce

| | How |
| --- | --- |
| M-1 | `test_slow_readers_do_not_use_up_the_process`. The attack itself: 1,500 threads that each send `GET /met`, then a byte every 3 seconds, to a process with a limit of 1,024 files. |
| M-2, M-3 | `test_the_leadership_notices_an_outage_too`. With processes: two orchestrators, the active one behind a `Gate`. Submit 60 runs, close the gate, wait for the other one to lead, open the gate. |
| M-4 | `test_being_slow_or_busy_is_no_outage` |
| M-5 | 150 runs of `fan_out(900)`, then all `POST /runs/{id}/cancel` at once. Compare `flowforge_steps_finished_total{node_type="other"}` with 0. |
| M-6 | Set `snapshot.FAILURES` to `SELECT 1/0 AS failures_open` after the first snapshot, with `RARE_SECONDS` and `INTERVAL_SECONDS` at 0.05 |
| M-7 | `gate.mute()` as the last thing in a transaction, then look into the table |

With `database.py` from before the corrections, both of its new tests fail.

## What was checked and held

| Question | How | Result |
| --- | --- | --- |
| API contract | `openapi()` of `8966341` and of this branch compared | The same 63,473 bytes |
| Format of messages, migrations, core, web interface, workflows of the CI | Difference of the files | No change |
| `API_RETRIES_ENABLED` | Search | `false` by default. `true` only in tests, demonstrations, benchmarks and one job of the CI, all from before. |
| Counted after the commit, not on rollback, not in a savepoint too early | Code of the hook, existing tests | Holds. The actions run after the session is closed, so outside of every lock. |
| Statements inside a lock | Code | None added. Three existing ones return one or two values more, only with metrics. |
| Unit of one task in another | Code: the only task started after a commit begins after the unit has ended | Holds |
| Labels | Code of every caller | Only values from lists. Errors of measuring are logged with their type and place, without the value. |
| Other methods, long lines, 200 headers, bytes that aren't HTTP, foreign `Host` | Program | 501, 414, 431, 400. No version of Python, nothing about the process. A foreign `Host` is answered, so a web page could read the numbers of a developer's machine by DNS rebinding. Accepted: there is nothing secret in them. |
| Port in use, bound address | Code and existing tests | The process goes on without metrics. `127.0.0.1` by default. |
| Garbage collection | Code | Only notes the time, so it can't wait for a lock that it holds itself |
| Dependencies | `uv.lock`, metadata of the package | Only `prometheus-client` 0.27.0, without dependencies, Apache-2.0 and BSD-2-Clause |
| Image of Prometheus | Compose file | Pinned to `v3.17.0`, by tag, as all other images |
| Limits for logs of containers | O-11 | Approved for 2D.1, so no scope beyond it |

## Tests in the first round

| | Result |
| --- | --- |
| Unit tests, Ruff, mypy | PASS. 1,114 tests. |
| `test_metrics_*` except the catalogue, and `test_distributed_leadership.py`, with all corrections | PASS, 46 |
| `test_metrics_catalogue.py` | **Failed in 4 of 4 runs at `33efc24`**: it expected a pool of 5 in the API, which is 15, and a lock of `wake` that never occurs. Corrected in `1936826`. Then PASS, 3 of 3. |
| All other integration tests | NOT RUN by this review |

### One failure without an explanation

`test_redis_restarts_while_steps_are_sent`, which is older than this milestone and runs without metrics, **failed once**, in a run of four files. Its message wasn't kept. Alone it passed 14 of 14 times with
this branch and 4 of 4 with `8966341`, and it passed in two other runs of the whole file. Nothing in the changes explains it, and nothing proves that they aren't the reason.

## Not checked by this review

- The cost. The reviewer ran no benchmark. In the second round it read the rules, the raw results and the medians of the series that were finished by then, but not the intervals and not the last series of the API.
- The corrections of C-2 and C-3, which were made after the second round.
- The complete suite of integration tests, the end-to-end tests, and the start with `docker-compose.monitoring.yml`.
- Long operation, memory over hours, several machines, clocks that differ.
- The plans of the snapshot's queries with very many rows.
- The code of the new benchmarks was only skimmed.
