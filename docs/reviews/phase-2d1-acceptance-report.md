# Phase 2D.1: acceptance report

Date: 2026-12-28. Milestone 2D.1 of [decision 0013](../decisions/0013-observability-and-reliability.md): metrics. For the owner's decision. Everything here was measured or run on one computer with 4 cores, unless it says *estimated*.

> **Limit on independence.** Developers and reviewer are the same AI in separate roles. The reviewer wrote none of the code. No other person has reviewed it.

## In short

All 72 metrics of the catalogue are built and tested. They are switched off by default, and a normal `docker compose up` doesn't change. With metrics, FlowForge loses 1.0 to 3.4 % of its throughput, and for each of the 12 loads the whole 95 %
interval is below the goal of 5 %. No migration, and no change of the API, of the messages in Redis or of the rules of execution.

| Topic | Page |
| --- | --- |
| How it works, with a diagram | [Metrics](../architecture/metrics.md) |
| All 72 metrics: name, unit, type, labels | [Catalogue](../architecture/metrics-catalogue.md) |
| Which test proves which metric: 72 of 72 PASS | [Metrics and their tests](phase-2d1-metric-tests.md) |
| Cost, method, intervals, raw results | [Benchmark](../benchmarks/phase-2d1.md) |
| Independent review: 13 findings, then 10 more | [Verification](phase-2d1-verification.md) |
| Switch on and check | [Monitoring](../development/monitoring.md) |

## Checks of the finished code

The jobs of `.github/workflows/ci.yml` weren't started on GitHub, because the quota was used up. Their commands ran locally, from a fresh clone.

| Job of the CI | What ran | Result |
| --- | --- | --- |
| Backend | Ruff, format, mypy, unit tests | PASS, 1,116 tests |
| Core rules | The core installed and imported alone, then its tests with the coverage of branches | PASS, 660 tests, 99.70 % (95 % needed) |
| Frontend | Lint, format, types, unit tests, unchanged code | PASS, 83 tests |
| Migrations and integration | `tests/integration` | PASS, 674 tests in 24 minutes, together with the next three jobs |
| Engine and crash recovery | The same run, and `demonstrate.py` | PASS |
| Redis delivery and recovery | The same run, and `deliver.py` | PASS |
| Distributed workers | The same run, and `distribute.py`, `retry.py`, `recover.py` | PASS, 3 of 3 demonstrations |
| Docker build and end-to-end | Images built, stack started, Playwright, then again with the switch for recovery runs open | PASS, 23 tests, then 5 for recovery runs |

Besides the CI:

| Check | Result |
| --- | --- |
| The older integration tests again, with metrics forced on in the process of the tests | **631 of 632. One failed**, because of an [older weakness](#one-failure-and-its-reason) that metrics make visible more often |
| Real Compose stack with Prometheus: API, orchestrator and two workers | PASS. All four are found and answer, exactly one leader, `/metrics` of the public port is 404, only `127.0.0.1` is open |
| Failure experiments | PASS, 62 of 62 |
| Links in the documents | PASS |

**The first complete run found one more error.** 673 of 673 tests passed normally, but with metrics forced on there were 8 errors: the counting of cancelled steps could open a connection to PostgreSQL after the pool was closed. The connection ended with
the process, so nothing was harmed. The review had found the same (C-2), and it had been accepted too easily. It is corrected in `23e22e7`, and everything in both tables ran again after it.

### One failure, and its reason

`test_everything_at_once[2]` ends all connections to PostgreSQL at random moments. With metrics forced on, a request got the answer 503 and the test failed. Repeated: 0 of 8 failed in the release before, 0 of 8 with this code without metrics, 6 of 12 with metrics.

**The weakness is older.** When PostgreSQL ends a connection, the driver first receives the message and a few milliseconds later the end of the connection. A request that takes the connection from the pool in between fails with 503, and the next
one works. That needs a pool with several connections. Measured with 300 requests right after such an end, while two engines worked:

| Connections in the pool of the API | Release before | This code, metrics off |
| --- | --- | --- |
| 1 | 0 of 400 | 0 of 300 |
| 2 | 66 of 300 | 68 of 300 |
| 5 | 71 of 300 | 95 of 300 |

With five, this code had more of them. One measurement each can't say whether that is more than chance.

The test usually has only one connection. With metrics, counting a cancelled run takes a second one for a moment, and it stays in the pool. An API that is really used has several anyway. Nothing is lost or executed twice. It isn't changed here, because
it is older behaviour, and is an open finding in [`TECHNICAL_DEBT.md`](../TECHNICAL_DEBT.md), proposed for 2D.4.

## Failure experiments

`tests/benchmarks/monitoring_failures.py`, real processes under load, each with metrics.

| What was broken | What had to hold |
| --- | --- |
| PostgreSQL away | Every process says so, counts one outage, and says when it is back |
| Redis away | The same, and no step is lost |
| A worker killed, the active orchestrator killed | Runs end correctly, and the numbers show it |
| All processes restarted | Counters begin at 0, the state comes back from PostgreSQL |
| Very many readers, and readers that never finish | Work goes on, the number of threads is limited |
| Port of the metrics in use | The process works without metrics and logs it once |

## The team

| Developer | Work |
| --- | --- |
| 01, lead | Shared contract: catalogue, registry, endpoint. Merging, corrections, the grouping that made it cheaper, benchmarks from the second series on |
| 02 | Requests of the API |
| 03 | Orchestrator and snapshot |
| 04 | Worker, runs and steps |
| 05 | PostgreSQL: transactions, pool, locks |
| 06 | Redis and delivery |
| 07 | Compose file, Prometheus, limits for logs, guide |
| 08 | Tests of all 72 metrics, and the table of tests |
| 09 | Benchmarks and failure experiments |
| 10 | Independent review in two rounds, with corrections of M-1 to M-4 |

- **At the same time:** 02 to 09 were started together, eight at once. After an interruption seven went on together. The review ran beside the end of the tests. At most two runs of integration tests were allowed at once, because of the 4 cores.
- **Time:** from 2026-12-27 14:34 UTC to 2026-12-28 12:05 UTC, with a pause of four hours because a usage limit was reached. The shared contract took about 10 minutes, the implementation and its merging under an hour, tests, review and corrections about another hour.
- **What held it up:** the benchmarks. They need the machine for themselves, and took about 14 hours.

## Dependencies

`prometheus-client` 0.27.0, without dependencies of its own. The image `prom/prometheus:v3.17.0`, only with the optional Compose file.

## Security and privacy

- Labels have only values from fixed lists. A test searches all answers of all processes for IDs, the password, and words from names, inputs, outputs and errors. It finds none.
- The port has no login. It is on `127.0.0.1` by default, and inside the containers' network with the optional Compose file. **Never make it public:** the numbers aren't secret, but many readers slow the work down.
- The review found that slow readers could use up a process (M-1). Corrected: at most 50 at once.

## Limits that stay

- **Two series weren't enough.** The goal was reached for the engine only after two changes. `POST`, one at a time, needed 96 more rounds. Their rule was written before.
- Unfavourable: the slowest 1 % take up to 6 % longer in the engine, and 10 % when 10 runs are started at once through the API.
- Five readers every second cost 5 %, twenty 15 %. One or two every 15 seconds are meant.
- Switched off, the cost for the API is only known roughly: 2 to 4 %, with intervals up to 8.9 %.
- Not proven exactly: rollbacks (only above 0), deadlocks (never caused), `process_*`, threads, delay of the event loop, garbage collection (only plausible).
- `test_redis_restarts_while_steps_are_sent` failed once for the reviewer, without a kept message. It passed in both complete runs and in both with metrics forced on. The reason is unknown.
- The cost was measured with the code of `a01c845`. Two small corrections came later, and neither is in the way of a step or a request: when a failed rare query is asked again, and what happens at the end of a process.
- These two corrections, `6c1e4cd` and `23e22e7`, have tests, but the independent review didn't look at them again.
- Not tested: hours of operation (2D.5), several machines, very many rows.
- More in [`TECHNICAL_DEBT.md`](../TECHNICAL_DEBT.md). No older finding was closed.

## Acceptance

| Condition | Result |
| --- | --- |
| All 72 metrics as in the catalogue | PASS |
| Each has an automated test | PASS |
| Off by default, normal start unchanged | PASS |
| Events counted only after the commit | PASS |
| Measuring never interrupts the work | PASS |
| Nothing private in labels, fewer than 5,000 series in each process | PASS |
| At most 5 % less throughput, with the whole interval | PASS, 12 of 12 loads |
| No migration, no change of the API, of messages or of execution | PASS |
| `API_RETRIES_ENABLED` is `false` | PASS |
| No older test weakened | PASS. One helper in `test_engine_fairness.py` and one in the benchmarks accept a new argument |
| Complete regression | PASS for every job of the CI. The additional run with metrics forced on: 1 of 632 failed, explained above |
| GitHub Actions | NOT RUN, on the owner's instruction |
