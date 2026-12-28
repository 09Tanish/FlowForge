# Metrics catalogue

**Built in Phase 2D.1.** [How it works](metrics.md), and [how to switch it on](../development/monitoring.md). It belongs to [decision 0013](../decisions/0013-observability-and-reliability.md), accepted on 2026-12-27.
Which test proves which metric is in the [list of tests](../reviews/phase-2d1-metric-tests.md).

72 metrics, in the Prometheus text format, which [decision 0009](../decisions/0009-redis-delivery.md) asked for (P2-8).

## Rules

1. **PostgreSQL holds the truth, a metric only shows it.** Nothing in FlowForge ever reads a metric to decide something.
2. **Count after the commit.** An event is counted by the process whose transaction saved it, once the commit has succeeded. So a step isn't counted twice, whatever is repeated. If a process dies
   between the commit and the counting, one event is missing in the metric, never in PostgreSQL.
3. **State comes from one place.** How many runs and steps there are is asked by the **active orchestrator** alone, every 15 seconds, with one bounded query. A standby exposes none of these metrics,
   so nothing is counted twice and nobody has to know which process is active.
4. **Only labels with a short, fixed list of values.** See [what is forbidden](#labels-that-are-forbidden).
5. **Every metric answers a question of the [dashboards](operational-dashboards.md)** or has an alert. If it does neither, it isn't built.

## How to read the tables

| Column | Meaning |
| --- | --- |
| From | **A** the API, **O** the active orchestrator, **W** each worker |
| Collected | *Event*: at the moment when it happens. *Scrape*: read from memory when somebody asks. *15 s* and *5 min*: by the query of rule 3. |
| Combine | How to add up several processes. Two orchestrators never both report a state, so `max` is right for it. |
| Series | The largest number for one process. A histogram has 14 buckets, and needs 17 series for each combination of labels. Where only some combinations can occur, only those are counted. |
| Reset | *Process*: starts at 0 with each process, and `rate()` handles that. *None*: a state that has no history. *PostgreSQL's statistics*: starts at 0 when somebody resets them, or after a crash of the server. |
| Alert | A proposal. **Bold** ones should wake somebody, others can wait for the morning. "–" means: only for looking. All of them have to be checked against the measurements of 2D.4. |

Buckets, the same for all durations: 1, 2.5, 5, 10, 25, 50, 100, 250, 500 ms, 1, 2.5, 5, 10 and 30 seconds. Durations of runs get longer ones, up to a day. More exact buckets cost series, and the
[measured](../benchmarks/phase-2d-baseline.md) times lie between 1 ms and 10 s.

## The metrics

### Runs

What happens to runs. `code` is `none`, `step_failed` or `deadline_exceeded`, so that an expired run is a failed one with its reason, as in PostgreSQL.

| Metric | What it is | Unit | Type | Labels | From | Collected | Combine | Series | Reset | Alert |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `flowforge_runs_created_total` | Runs that were accepted. A repeated request with the same key isn't counted. | runs | Counter | `kind`: new, recovery | A | Event | Sum of rates | 2 | Process | – |
| `flowforge_runs_started_total` | Runs that began | runs | Counter | – | O | Event | Sum of rates | 1 | Process | Stands still while runs are pending |
| `flowforge_runs_finished_total` | Runs that ended: completed, failed, cancelled, expired | runs | Counter | `state`, `code` | W, O, A | Event | Sum of rates, by state | 4 | Process | **Share of failures** |
| `flowforge_runs` | Runs that haven't ended | runs | Gauge | `state`: pending, running, parked | O | 15 s | Max | 3 | None | Pending grows |
| `flowforge_runs_limit` | `ENGINE_MAX_ACTIVE_RUNS` | runs | Gauge | – | O | Scrape | Max | 1 | None | Running ≥ 90 % of it |
| `flowforge_oldest_pending_run_seconds` | Age of the oldest run that hasn't started, 0 without one | seconds | Gauge | – | O | 15 s | Max | 1 | None | **More than 60** |
| `flowforge_run_queue_seconds` | From creating a run to its start | seconds | Histogram | – | O | Event | Sum of buckets, then P95 | 17 | Process | P95 above the target |
| `flowforge_run_duration_seconds` | From its start to its end, including waiting for retries | seconds | Histogram | `state` | W, O, A | Event | Sum of buckets, then P95 | 51 | Process | – |
| `flowforge_workflow_versions_published_total` | Published versions | versions | Counter | – | A | Event | Sum of rates | 1 | Process | – |

### Steps

`node_type` is a type that this release registers, with its version, such as `core.merge@1`. A type that a worker doesn't know is `other`.

| Metric | What it is | Unit | Type | Labels | From | Collected | Combine | Series | Reset | Alert |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `flowforge_steps` | Steps that are in progress or could be | steps | Gauge | `state`: ready, running, waiting | O | 15 s | Max | 3 | None | – |
| `flowforge_oldest_ready_step_seconds` | Since when the oldest ready step could have been claimed | seconds | Gauge | – | O | 15 s | Max | 1 | None | **More than 60 with free places** |
| `flowforge_steps_finished_total` | Steps that ended | steps | Counter | `node_type`, `state`: succeeded, failed, skipped, cancelled, reused | W, O, A | Event | Sum of rates | 65 | Process | – |
| `flowforge_steps_failed_total` | Steps that failed for good. `reason` is the saved [final reason](retry-policy.md): retry exhaustion is `retries_exhausted`, `time_exhausted` and `losses_exhausted`. | steps | Counter | `node_type`, `code`, `reason` | W, O | Event | Sum of rates, by code | 401 | Process | **`reason="outcome_unknown"` above 0**, `code="internal_error"` above 0 |
| `flowforge_step_attempts_total` | Attempts that ended | attempts | Counter | `node_type`, `outcome`: succeeded, failed, retry_scheduled, lost, cancelled | W, O, A | Event | Sum of rates | 65 | Process | – |
| `flowforge_node_execution_seconds` | Only the handler of the node, without FlowForge around it | seconds | Histogram | `node_type`, `outcome`: succeeded, failed, timeout | W | Event | Sum of buckets, then P95 by type | 663 | Process | P95 near the time limit |
| `flowforge_step_phase_seconds` | **Where the time of a step goes.** `dispatch`: ready until sent. `delivery`: sent until received. `local`: received until the worker looks at it. `claim`, `load`, `execute`, `save`. | seconds | Histogram | `phase` | O, W | Event | Sum of buckets, then P95 by phase | 119 | Process | **P99 of `local` above 1 second** |

### Delivery through Redis

Dispatch latency and consumption latency are the phases `dispatch`, `delivery` and `local` above. They aren't measured twice.

| Metric | What it is | Unit | Type | Labels | From | Collected | Combine | Series | Reset | Alert |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `flowforge_messages_sent_total` | Messages for the stream | messages | Counter | `kind`: first, again | O | Event | Sum of rates | 2 | Process | `again` above 5 % of `first` |
| `flowforge_messages_failed_total` | Messages that couldn't be sent, read or acknowledged | messages | Counter | `step`: send, read, acknowledge, signal; `reason`: unavailable, refused, missing | O, W | Event | Sum of rates | 12 | Process | Above 0 for 5 minutes |
| `flowforge_messages_reclaimed_total` | Taken over from a worker that neither used nor refused them. Redis says so with each message, and today it is thrown away. | messages | Counter | – | W | Event | Sum of rates | 1 | Process | Grows without a crash |
| `flowforge_messages_expired_total` | Removed because of their age | messages | Counter | – | O | Event | Sum of rates | 1 | Process | – |
| `flowforge_claims_total` | What became of the messages: accepted, declined, or refused as duplicate, outdated (stale), run_not_running, unknown_step, unknown_attempt, step_not_ready | claims | Counter | `result` | W | Event | Sum of rates, by result | 8 | Process | Refused above 10 % of accepted |
| `flowforge_stream_messages` | Messages in the stream, and those that a worker has received but not acknowledged | messages | Gauge | `state`: all, pending | O | 15 s | Max | 2 | None | More than twice the backlog |
| `flowforge_redis_command_seconds` | Sending a batch, acknowledging one | seconds | Histogram | `command`: send, acknowledge | O, W | Event | Sum of buckets, then P95 | 34 | Process | P95 above 50 ms |
| `flowforge_reconciliations_total` | The stream or its group was missing and was created again | times | Counter | `found`: nothing, no_group | O | Event | Sum of rates | 2 | Process | **Any, after the first start** |
| `flowforge_dependency_up` | 1 if the last use of PostgreSQL or Redis worked | 0 or 1 | Gauge | `dependency` | A, O, W | Event | Min | 2 | None | **0 for 30 seconds** |
| `flowforge_dependency_outage_seconds` | How long an outage lasted, noted at its end. Its `_count` is the number of disconnections. | seconds | Histogram | `dependency` | A, O, W | Event | Sum | 34 | Process | – |

### Workers

Workers are told apart by the label `instance`, which the collector adds. FlowForge sends no label for a worker.

| Metric | What it is | Unit | Type | Labels | From | Collected | Combine | Series | Reset | Alert |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `flowforge_workers` | Workers in the registry | workers | Gauge | `state`: starting, healthy, draining, offline | O | 15 s | Max | 4 | None | **Healthy is 0** |
| `flowforge_worker_heartbeat_age_seconds` | The oldest report of a worker that isn't offline | seconds | Gauge | – | O | 15 s | Max | 1 | None | More than 10 |
| `flowforge_worker_places` | `ENGINE_CONCURRENCY` | places | Gauge | – | W | Scrape | Sum | 1 | None | – |
| `flowforge_worker_places_used` | Places with a step, and places that an abandoned handler still holds | places | Gauge | `by`: step, abandoned | W | Scrape | Sum, max by instance | 2 | None | **`abandoned` above 0 for 5 minutes** |
| `flowforge_worker_messages_received` | Received, and still waiting for this worker | messages | Gauge | – | W | Scrape | Max by instance | 1 | None | – |
| `flowforge_handlers_abandoned_total` | Handlers that went on after their time | handlers | Counter | `node_type` | W | Event | Sum of rates | 13 | Process | Any |
| `flowforge_worker_ends_total` | How workers went away. `stuck` ended itself because every place was abandoned. `stopped` and `stuck` are counted just before the port closes, so they are almost never collected: **no alert may rely on them.** | workers | Counter | `end`: stopped, silent, stuck | O, W | Event | Sum of rates | 3 | Process | `silent` more than 3 an hour |
| `flowforge_lease_renewals_total` | Extensions of leases. `gone`: the attempt isn't ours any more. | renewals | Counter | `result`: renewed, gone, failed | W | Event | Sum of rates | 3 | Process | `failed` above 0 |
| `flowforge_leases` | Open attempts whose lease is valid, or over | attempts | Gauge | `state`: active, expired | O | 15 s | Max | 2 | None | Expired above 0 for 30 seconds |
| `flowforge_attempts_lost_total` | Attempts whose worker disappeared | attempts | Counter | `node_type` | O | Event | Sum of rates | 13 | Process | **More than 5 in 10 minutes** |
| `flowforge_loss_detection_seconds` | From the end of the lease until the loss was saved. The guarantee of [F-24](../reviews/f24-lock-starvation.md) as a number. | seconds | Histogram | – | O | Event | Sum of buckets, then P99 | 17 | Process | P99 above 2 s |

### PostgreSQL

`operation` is one of claim, load, save, renew, report, search, record, start, wake, recover, expire, snapshot, request.

| Metric | What it is | Unit | Type | Labels | From | Collected | Combine | Series | Reset | Alert |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `flowforge_db_pool_connections` | Connections of this process | connections | Gauge | `state`: used, idle, limit | A, O, W | Scrape | Max by instance | 3 | None | Used equals limit for 1 minute |
| `flowforge_db_checkout_seconds` | Waiting for a free connection of the pool, with the check that it is still alive | seconds | Histogram | – | A, O, W | Event | Sum of buckets, then P99 | 17 | Process | **P99 above 100 ms** |
| `flowforge_db_transaction_seconds` | From the first statement to the end | seconds | Histogram | `operation`, `result`: committed, failed | A, O, W | Event | Sum of buckets, then P95 by operation | 442 | Process | `failed` grows |
| `flowforge_db_statement_seconds` | Statements. Their count, divided by the attempts, is the number of statements per step. | seconds | Histogram | `operation` | A, O, W | Event | Sum of buckets, then P95 | 221 | Process | – |
| `flowforge_db_run_lock_wait_seconds` | Waiting for the lock on a run | seconds | Histogram | `operation`: claim, save, recover, wake, cancel | A, O, W | Event | Sum of buckets, then P95 | 85 | Process | P95 above 1 s |
| `flowforge_db_run_lock_held_seconds` | From getting the lock to the commit | seconds | Histogram | `operation`: the same | A, O, W | Event | Sum of buckets, then P95 | 85 | Process | P99 above 100 ms |
| `flowforge_state_loads_total` | How a process got the state of a run. `complete` is the expensive one. | loads | Counter | `how`: remembered, caught_up, complete | O, W | Event | Sum of rates | 3 | Process | `complete` above 5 % |
| `flowforge_db_server_connections` | Connections to the server by state, and its limit | connections | Gauge | `state`: active, idle, idle_in_transaction, limit | O | 15 s | Max | 4 | None | **All together above 80 % of the limit** |
| `flowforge_db_server_waiting` | Connections that wait for a lock | connections | Gauge | – | O | 15 s | Max | 1 | None | Above 0 for 1 minute without a busy run |
| `flowforge_db_oldest_transaction_seconds` | Age of the oldest open transaction, whoever it belongs to | seconds | Gauge | – | O | 15 s | Max | 1 | None | **More than 10** |
| `flowforge_db_deadlocks_total` | Deadlocks that PostgreSQL resolved, from `pg_stat_database` | deadlocks | Counter | – | O | 15 s | Max | 1 | PostgreSQL's statistics | **Any** |
| `flowforge_db_rollbacks_total` | Failed transactions, from the same view | transactions | Counter | – | O | 15 s | Max | 1 | PostgreSQL's statistics | Grows |
| `flowforge_db_size_bytes` | Size of each table with its indexes | bytes | Gauge | `table` | O | 5 min | Max | 17 | None | Days until the disk is full |

### Retries and recovery

The names that 2C [proposed](phase-2c-readiness.md#numbers-for-milestone-2d) are kept. While the [switch](phase-2c-readiness.md#the-switch) is closed, all of them stay 0, except lost attempts and open failures.

| Metric | What it is | Unit | Type | Labels | From | Collected | Combine | Series | Reset | Alert |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `flowforge_step_retries_total` | Failures after which a retry was planned | retries | Counter | `node_type`, `code` | W | Event | Sum of rates | 62 | Process | **Sudden growth: a service is away** |
| `flowforge_step_retries_due_total` | Retries whose time came and that became ready, so that they were executed | retries | Counter | – | O | Event | Sum of rates | 1 | Process | – |
| `flowforge_retried_steps_total` | Steps with at least one retry, when they ended. The share of `succeeded` is the success rate. | steps | Counter | `node_type`, `state`: succeeded, failed | W, O | Event | Ratio of rates | 26 | Process | Succeeded below 50 % |
| `flowforge_retry_lag_seconds` | From the time that was saved to being ready | seconds | Histogram | – | O | Event | Sum of buckets, then P99 | 17 | Process | P99 above 5 s |
| `flowforge_steps_overdue` | Waiting steps whose time has passed | steps | Gauge | – | O | 15 s | Max | 1 | None | Above 0 for 1 minute |
| `flowforge_oldest_overdue_step_seconds` | How late the oldest of them is | seconds | Gauge | – | O | 15 s | Max | 1 | None | **More than 60** |
| `flowforge_recovery_runs_finished_total` | Ends of runs that continue another one. With `runs_created_total{kind="recovery"}` it gives the success rate. | runs | Counter | `state` | W, O, A | Event | Ratio of rates | 3 | Process | – |
| `flowforge_failures_open` | Failed runs that nobody has reviewed. Terminal failures as a whole are `runs_finished_total{state="failed"}`. | runs | Gauge | – | O | 5 min | Max | 1 | None | For the team to choose |

### Process and system

The first four come from the library, under its own names. They exist only on Linux, which all containers are.

| Metric | What it is | Unit | Type | Labels | From | Collected | Combine | Series | Reset | Alert |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `process_cpu_seconds_total` | CPU time of the process | seconds | Counter | – | A, O, W | Scrape | Rate by instance | 1 | Process | More than 0.9 cores: Python has no more |
| `process_resident_memory_bytes` | Memory of the process | bytes | Gauge | – | A, O, W | Scrape | Max by instance | 1 | None | Growth over hours |
| `process_open_fds` | Open files and connections | files | Gauge | – | A, O, W | Scrape | Max by instance | 1 | None | Growth over hours |
| `process_start_time_seconds` | When the process began. A change is a restart of its container. The number of processes is `count(up)`. | seconds since 1970 | Gauge | – | A, O, W | Scrape | `changes()` by instance | 1 | None | More than 3 restarts in 15 minutes |
| `flowforge_process_threads` | Threads, also those of abandoned handlers | threads | Gauge | – | A, O, W | Scrape | Max by instance | 1 | None | Growth over hours |
| `flowforge_event_loop_delay_seconds` | How much later than asked a timer of 0.5 seconds ends | seconds | Histogram | – | A, O, W | 0.5 s | Sum of buckets, then P99 | 17 | Process | **P99 above 250 ms** |
| `flowforge_gc_pause_seconds` | How long the garbage collection stopped everything | seconds | Histogram | `generation`: 0, 1, 2 | A, O, W | Event | Sum of buckets, then max | 51 | Process | P99 above 100 ms |
| `flowforge_loop_pass_seconds` | One pass of a loop of the engine | seconds | Histogram | `loop`: orchestrator, recovery, dispatcher, worker | O, W | Event | Sum of buckets, then P99 | 68 | Process | P99 above 1 s |
| `flowforge_loop_last_success_seconds` | When a loop last worked. The same fact as the files of the health check. | seconds since 1970 | Gauge | `loop` | O, W | Event | `time() - max` | 4 | None | **More than 30 seconds ago** |
| `flowforge_snapshot_age_seconds` | Age of all numbers that are collected every 15 seconds | seconds | Gauge | – | O | Scrape | Max | 1 | None | **More than 60: these numbers can't be trusted** |
| `flowforge_leader` | 1 in the active orchestrator | 0 or 1 | Gauge | – | O | Scrape | Sum | 1 | None | **Not exactly 1 for 30 seconds** |
| `flowforge_build_info` | Release and role of the process | always 1 | Gauge | `version`; `role`: api, orchestrator, worker, all | A, O, W | Scrape | – | 1 | None | Two versions longer than an update takes |

### API

Not among the categories that were asked for, but the first question of an operator.

| Metric | What it is | Unit | Type | Labels | From | Collected | Combine | Series | Reset | Alert |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `flowforge_http_request_seconds` | Requests. `route` is the pattern `/runs/{run_id}`, never the path. Unknown paths are `other`, and so is a method that the path doesn't have. | seconds | Histogram | `route`; `method`: GET, POST, PUT, PATCH, DELETE, other; `status`: 2xx, 4xx, 5xx | A | Event | Sum of buckets, then P95 by route | 3264 | Process | **5xx above 1 %** |
| `flowforge_http_requests_in_progress` | Requests at this moment | requests | Gauge | – | A | Scrape | Sum | 1 | None | – |

## How many series that is

| | Series at most |
| --- | --- |
| One API process | 4,419 |
| The orchestrator | 1,940 |
| One worker | 2,575 |
| One engine with both roles | 2,694 |
| Development: API, orchestrator, 4 workers | 16,659 |
| Two API processes, two orchestrators, 10 workers | 38,468 |

- **They don't grow with the number of runs, workflows, users or errors.** Only with processes, node types and routes.
- Every new node type adds about 101 series to each worker. The connectors of Phase 4 are about to add many types. **Limit: 34 types** with all six of today, then `node_execution_seconds` is grouped by family.
- A process can produce [1,000 series in 4 ms and 5,000 in 20 ms](../benchmarks/phase-2d-baseline.md#what-a-measurement-costs). During that time, nothing else happens in it. So a test fails when a process can
  have more than **5,000 series**, and Prometheus ignores a process that has more.

## Labels that are forbidden

| Never a label | Why | Where it is instead |
| --- | --- | --- |
| ID of a run, step, attempt, workflow, worker | One series for each, forever. 100,000 runs a day would be 100,000 new series. | Logs, and the [timeline of a run](distributed-tracing.md#the-timeline-of-a-run) |
| Names of workflows and nodes, reasons that a person entered | Chosen by users: unlimited, and may contain anything | API and web interface |
| Inputs, outputs, settings | Sensitive | The API, for people who may see them |
| Messages of errors, addresses with parameters | Unlimited, and may contain secrets | A stable `code`, and a `reference` that leads to the log |
| Credentials, tokens, host names of databases | Secret | Nowhere |

A test creates a registry with every event, compares all label values with the lists in the code, and fails for a value that isn't in one.

## From a number to one run

A metric says *that* something is wrong. These lead to the run, without a single unbounded label:

1. **The number** with its bounded labels: `flowforge_steps_failed_total{node_type="core.merge@1", code="missing_input"}` grows.
2. **The list** with the same words: `GET /failures?code=missing_input` shows the runs. It [takes 10 ms](../benchmarks/phase-2c3.md) with 100,000 failed ones. For slow runs, the `slowest` list of the
   [timeline](distributed-tracing.md#the-timeline-of-a-run) is new.
3. **The run**: its timeline shows each attempt with its phases, from PostgreSQL.
4. **The log**: `run_id`, `step` and `attempt` are in every entry of a step, and the `reference` of an error leads to its frames.

## What isn't measured, and why

| Asked for | Decision |
| --- | --- |
| Completion throughput, retry success rate, recovery success rate | They are rates of counters, so the collector calculates them. A ready-made rate can't be added up. |
| Statements for each step | The same: `db_statement_seconds_count` divided by the attempts |
| Time of each single query | `pg_stat_statements` in PostgreSQL knows it better, and costs FlowForge nothing. It is optional, because it is a setting of the server: see the [dashboard](operational-dashboards.md#5-database-performance). |
| Deadlocks and failed transactions of each process | PostgreSQL counts them for everybody |
| Container restarts | A process can't see that its container was restarted. A new start time shows it. |
| CPU and memory of PostgreSQL and Redis, disk | Exporters exist for that. Optional, Phase 5. FlowForge only reports the size of its tables. |
