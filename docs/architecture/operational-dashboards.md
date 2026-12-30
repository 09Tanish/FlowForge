# Operational dashboards

**Built in milestone 2D.4**, as files for Grafana in `infrastructure/grafana/`. [How to start them](../development/monitoring.md#charts). The metrics are in the [catalogue](metrics-catalogue.md), without their prefix `flowforge_`. The decision is [0013](../decisions/0013-observability-and-reliability.md).

The rules for the alerts are in `infrastructure/monitoring/alerts.yml`, as the owner decided (O-5). The drawings below are the plan. The files differ in details, such as a line for each worker instead of a table. FlowForge works without them. The page of the web interface that shows operations is Phase 3.

Whoever has no Prometheus still has [`GET /operations`](../api/operations.md) for this moment, `/metrics` as text, the timeline of a run, and the logs.

## How they lead to the reason

```mermaid
flowchart TD
    A[1 Platform overview] -->|Runs fail or are slow| B[2 Workflow execution]
    A -->|Work is waiting| D[4 Queue and delivery]
    A -->|Something is close to its limit| I[9 Capacity]
    B -->|Failures| G[7 Failures and incidents]
    B -->|Slow, phase claim or save| E[5 Database]
    B -->|Slow, phase local or execute| C[3 Workers]
    D -->|Free places, but nothing arrives| E
    D -->|No free places| C
    C --> H[8 Resources]
    E --> I
    G -->|Retries| F[6 Retries and recovery]
    G --> R[Timeline of one run]
    F --> R
    R --> L[Log entries with run_id]
```

No dashboard has a list of runs. A metric doesn't know any, by [design](metrics-catalogue.md#from-a-number-to-one-run). Each panel names the request that gives the list.

## 1. Platform overview

**For** everybody, also somebody who was just woken. **Answers:** Is the platform healthy? How many workflows are running? How much work is waiting?

```text
+--------------+--------------+--------------+--------------+--------------+
| ORCHESTRATOR | WORKERS      | POSTGRESQL   | REDIS        | NUMBERS FROM |
| 1 active     | 4 healthy    | up           | up           | 9 s ago      |
+--------------+--------------+--------------+--------------+--------------+
| Runs: pending 3   running 41   parked 0   of 1,000 allowed               |
+-------------------------------------+------------------------------------+
| Runs that ended, by result (stacked)| Oldest waiting run and step        |
+-------------------------------------+------------------------------------+
| Share of failed runs                | API: requests, P95, share of 5xx   |
+-------------------------------------+------------------------------------+
```

- **Metrics:** `leader`, `workers`, `dependency_up`, `snapshot_age_seconds`, `runs`, `runs_limit`, `runs_finished_total`, `oldest_pending_run_seconds`, `oldest_ready_step_seconds`, `http_request_seconds`
- **Warnings:** no active orchestrator or more than one, no healthy worker, numbers older than 60 s, oldest run waiting for more than 60 s
- **Next:** any of the others, along the arrows above
- **Do:** no orchestrator: look at its container and its log. **Old numbers: trust none of the others**, look at PostgreSQL first.

## 2. Workflow execution

**For** whoever runs workflows. **Answers:** Why is a workflow slow? Where is the time spent?

```text
+--------------------------------------------------------------------------+
| WHERE THE TIME OF A STEP GOES (P95, stacked by phase)                    |
| dispatch ## delivery # local ##### claim ### load # execute ######## save|
+-------------------------------------+------------------------------------+
| Duration of runs: P50, P95, P99     | Waiting before the start: P50, P95 |
+-------------------------------------+------------------------------------+
| Handler time by type of node        | Steps that ended, by result        |
+-------------------------------------+------------------------------------+
```

- **Metrics:** `step_phase_seconds`, `run_duration_seconds`, `run_queue_seconds`, `node_execution_seconds`, `steps_finished_total`, `steps`
- **Warnings:** P99 of the phase `local` above 1 s, P95 of `run_queue_seconds` above its [target](phase-2d-readiness.md#proposed-targets)
- **Next:** `GET /runs?state=running`, then the timeline of a run
- **Do:** `execute` is large: the node or the service behind it is slow. `local` or `delivery`: too few workers, or one locked run. `claim` or `save`: many steps of one large run, dashboard 5.

## 3. Workers

**For** operators. **Answers:** Which worker is overloaded? Do workers lose their leases again and again?

| Worker (`instance`) | Places used | Abandoned | Received and waiting | CPU | Memory | Restarts in 1 h |
| --- | --- | --- | --- | --- | --- | --- |
| *one row for each* | bar | red above 0 | number | bar | line | number |

- **Metrics:** `workers`, `worker_places`, `worker_places_used`, `worker_messages_received`, `worker_heartbeat_age_seconds`, `worker_ends_total`, `handlers_abandoned_total`, `lease_renewals_total`, `attempts_lost_total`, `process_*`
- **Charts:** used places of all places over time, lost attempts by type of node, ends of workers by reason
- **Warnings:** abandoned handlers for 5 minutes, more than 5 lost attempts in 10 minutes, workers that end silently
- **Next:** `GET /operations` has the same workers with their ID. Then the log of that worker.
- **Do:** many lost attempts and more memory: probably killed by the system, so look at the limit of the container. Abandoned handlers: find the type of node, and correct its time limit or its code.

## 4. Queue and delivery

**For** operators. **Answers:** How much work is waiting? Is Redis delayed?

```text
  ready in PostgreSQL          in Redis            in workers        executing
  +----------------+     +----------------+     +-------------+     +-----------+
  | steps = 5,210  | --> | messages = 20  | --> | received = 3| --> | places 16 |
  | oldest 12 s    |     | pending 11     |     |             |     | of 16     |
  +----------------+     +----------------+     +-------------+     +-----------+
         dispatch P95 8 ms        delivery P95 4 ms       local P95 2 ms
```

- **Metrics:** `steps`, `oldest_ready_step_seconds`, `stream_messages`, `worker_messages_received`, `worker_places_used`, `messages_sent_total`, `messages_failed_total`, `messages_reclaimed_total`, `claims_total`, `redis_command_seconds`, `reconciliations_total`, `dependency_outage_seconds`
- **Warnings:** oldest ready step above 60 s **while places are free**, repeated messages above 5 %, a stream that had to be created again
- **Next:** dashboard 3 if all places are used, 5 if they aren't
- **Do:** a long queue with full places is no fault, only more work than workers. More workers help until the [limit](capacity-planning.md). After a loss of Redis: nothing, the orchestrator sends everything again. **Never** delete the stream by hand to "clean up".

## 5. Database performance

**For** operators and developers. **Answers:** Which queries are expensive? What waits for what?

```text
+-------------------------------------+------------------------------------+
| Lock on a run: waiting P95, held P95| Connections by state, with limit   |
+-------------------------------------+------------------------------------+
| Transactions: P95 by operation      | Waiting for a connection: P99      |
+-------------------------------------+------------------------------------+
| Statements for each step            | Complete loads of a run, share     |
+-------------------------------------+------------------------------------+
| Oldest transaction | Deadlocks | Size of the tables, growth in a day      |
+--------------------------------------------------------------------------+
```

- **Metrics:** all `db_*`, `state_loads_total`
- **Warnings:** connections above 80 % of the limit, any deadlock, a transaction older than 10 s, waiting for a connection above 100 ms
- **Next:** *Which query exactly?* PostgreSQL answers that with `pg_stat_statements`. It is a setting of the server (`shared_preload_libraries`) and shows queries without their values. **Optional**, with a prepared query in the documentation.
- **Do:** long waits for the lock, held for a short time: one large run, more workers don't help. Held for long: look for the oldest transaction and whom it belongs to (`application_name`).

## 6. Retries and recovery

**For** operators, and for whoever repairs failed runs. **Answers:** Do retries pile up? How long does recovery take? Empty as long as `API_RETRIES_ENABLED` is `false`, apart from lost attempts.

- **Metrics:** `step_retries_total`, `step_retries_due_total`, `retried_steps_total`, `retry_lag_seconds`, `steps{state="waiting"}`, `steps_overdue`, `oldest_overdue_step_seconds`, `recovery_runs_finished_total`, `attempts_lost_total`, `loss_detection_seconds`
- **Charts:** planned and executed retries as two lines, waiting steps over time, share of retried steps that succeeded by type, lag P50 and P99, recovery runs by result
- **Warnings:** planned retries grow while executed ones stand still, overdue steps for more than 60 s, a loss that is noticed later than 2 s after the end of the lease
- **Next:** `GET /failures?recovered=false`
- **Do:** many retries with `dependency_unavailable`: the service is away, wait. The [limits against a storm](retry-scheduling.md) work by themselves.

## 7. Failures and incidents

**For** whoever is on call. **Answers:** What fails, since when, and does a person have to act?

| Panel | Metric |
| --- | --- |
| Failures by code, stacked, 24 hours | `steps_failed_total` by `code` |
| **Needs a person**: unknown outcomes | `steps_failed_total{reason="outcome_unknown"}` |
| Table: type of node, code, reason, number | `steps_failed_total` |
| Failed runs that nobody has reviewed | `failures_open` |
| Internal errors | `steps_failed_total{code="internal_error"}`, 5xx of the API |
| Outages with their duration | `dependency_outage_seconds`, restarts, changes of the leader as marks |

- **Warnings:** any unknown outcome, any internal error, share of failed runs above what is usual
- **Next:** `GET /failures?code=…`, then the timeline, then the log by `reference`
- **Do:** unknown outcome: look in the other system **before** continuing the run, see [recovery safety](recovery-safety.md).

## 8. Resources

**For** operators and developers. **Answers:** Does memory grow? Is a process blocked?

- **Metrics:** `process_cpu_seconds_total`, `process_resident_memory_bytes`, `process_threads`, `process_open_fds`, `event_loop_delay_seconds`, `gc_pause_seconds`, `loop_pass_seconds`, `loop_last_success_seconds`, `process_start_time_seconds`
- **Charts:** one line for each process, over 24 hours and 7 days, because leaks are slow
- **Warnings:** CPU of a process above 0.9 cores, event loop later than 250 ms, memory that grows by more than 10 % in 24 hours with the same load, a loop without success for 30 s
- **Next:** dashboard 3 for the worker, dashboard 2 for its steps
- **Do:** one worker at 0.9 cores: add workers, not places. Memory grows: restart that worker, which costs nothing, and keep its numbers for the report.

## 9. Capacity

**For** whoever plans. **Answers:** How many workflows can run safely? What is the next limit?

| Used of the limit | Used | Limit |
| --- | --- | --- |
| Connections of PostgreSQL | `db_server_connections`, all but `limit` | `db_server_connections{state="limit"}` |
| Pool of each process | `db_pool_connections{state="used"}` | `db_pool_connections{state="limit"}` |
| Places for steps | `worker_places_used` | `worker_places` |
| Active runs | `runs{state="running"}` | `runs_limit` |
| Disk | `db_size_bytes`, growth in 7 days | What the operator has |
| Throughput | `steps_finished_total` | What was [measured](../benchmarks/phase-2d-baseline.md) on this machine |

- **Form:** one bar for each row, the fullest on top, with a date when it is full if the growth continues
- **Warnings:** 80 % of any limit, disk full in less than 14 days
- **Do:** follow [what limits first](capacity-planning.md#what-limits-first). More workers can also make things slower.
