# Phase 2D.1: metrics and their tests

Date: 2026-12-27. Which test proves each of the 72 metrics of the [catalogue](../architecture/metrics-catalogue.md).

> **Not finished.** This was written while the metrics were being built. No result is in here yet: every status is NOT RUN. The columns "Tests of the developers" and
> "Status" are filled in after all branches are merged, from real runs.

> **Limit on independence.** The tests of this page were written from the catalogue, before the code that they test was finished. Only the middleware of the API
> was read before, to count its series. But the same AI wrote both, and no other person has reviewed them.

## Tests for all metrics together

| Test | What it proves |
| --- | --- |
| `packages/shared/tests/test_metric_catalogue.py` | Document and code agree for each metric: name, type, labels with all their values, roles, collection, unit, buckets. No label is on the forbidden list. The sums in the document are right. A process in which everything has happened that can happen has fewer than 5,000 series. |
| `test_every_metric_has_a_check` | Every metric of the catalogue is in one of the two lists of checks below |
| `test_every_number_is_right` | The numbers themselves, with real processes: see below |
| `test_without_a_port_nothing_is_there` | Without `METRICS_PORT` no process opens a port, and the library isn't even loaded |

## What `test_every_number_is_right` does

One API, two orchestrators and three workers, each with a port. They execute every built-in node type, and runs that succeed, skip a branch, fail, retry, use up their retries, miss
their deadline, run into the time limit, are cancelled during a step and while waiting, and are continued. A worker is killed during two steps, and the active orchestrator is killed as well. One
worker loses PostgreSQL for a while. Redis loses its group, and then everything. Six kinds of outdated messages arrive.

- **Equal to PostgreSQL**: the metric, added up over all processes including the killed ones, is what SQL counts in `runs`, `steps`, `step_attempts` and `run_events`.
- **Plausible**: PostgreSQL doesn't know this number. The test checks that it was seen, from each role that has it, with the values of the labels that this story causes, and in a sensible range.

In every answer of every process, several times a second, it also checks that only metrics of this role are there, with exactly the labels and values of the catalogue. At the end it searches everything that
was ever answered for IDs, the password, and a word that is in all names, inputs, outputs, keys and errors.

## The metrics

### Runs

| Metric | Type | From | Value proven by `test_every_number_is_right` | Tests of the developers | Status |
| --- | --- | --- | --- | --- | --- |
| `flowforge_runs_created_total` | Counter | A | **Equal to PostgreSQL**, each combination of labels | TO FILL | NOT RUN |
| `flowforge_runs_started_total` | Counter | O | **Equal to PostgreSQL**, each combination of labels | TO FILL | NOT RUN |
| `flowforge_runs_finished_total` | Counter | A, O, W | **Equal to PostgreSQL**, each combination of labels | TO FILL | NOT RUN |
| `flowforge_runs` | Gauge | O | Plausible, and **equal to PostgreSQL** after the takeover | TO FILL | NOT RUN |
| `flowforge_runs_limit` | Gauge | O | Plausible | TO FILL | NOT RUN |
| `flowforge_oldest_pending_run_seconds` | Gauge | O | Plausible, and **equal to PostgreSQL** after the takeover. Only 0: a waiting run needs a test of its own | TO FILL | NOT RUN |
| `flowforge_run_queue_seconds` | Histogram | O | **Equal to PostgreSQL**, each combination of labels, and the seconds | TO FILL | NOT RUN |
| `flowforge_run_duration_seconds` | Histogram | A, O, W | **Equal to PostgreSQL**, each combination of labels, and the seconds | TO FILL | NOT RUN |
| `flowforge_workflow_versions_published_total` | Counter | A | **Equal to PostgreSQL** | TO FILL | NOT RUN |

### Steps

| Metric | Type | From | Value proven by `test_every_number_is_right` | Tests of the developers | Status |
| --- | --- | --- | --- | --- | --- |
| `flowforge_steps` | Gauge | O | Plausible, and **equal to PostgreSQL** after the takeover | TO FILL | NOT RUN |
| `flowforge_oldest_ready_step_seconds` | Gauge | O | Plausible. Only its range: a waiting step needs a test of its own | TO FILL | NOT RUN |
| `flowforge_steps_finished_total` | Counter | A, O, W | **Equal to PostgreSQL**, each combination of labels | TO FILL | NOT RUN |
| `flowforge_steps_failed_total` | Counter | O, W | **Equal to PostgreSQL**, each combination of labels | TO FILL | NOT RUN |
| `flowforge_step_attempts_total` | Counter | A, O, W | **Equal to PostgreSQL**, each combination of labels | TO FILL | NOT RUN |
| `flowforge_node_execution_seconds` | Histogram | W | Plausible | TO FILL | NOT RUN |
| `flowforge_step_phase_seconds` | Histogram | O, W | Plausible | TO FILL | NOT RUN |

### Delivery through Redis

| Metric | Type | From | Value proven by `test_every_number_is_right` | Tests of the developers | Status |
| --- | --- | --- | --- | --- | --- |
| `flowforge_messages_sent_total` | Counter | O | Plausible | TO FILL | NOT RUN |
| `flowforge_messages_failed_total` | Counter | O, W | Plausible | TO FILL | NOT RUN |
| `flowforge_messages_reclaimed_total` | Counter | W | Plausible | TO FILL | NOT RUN |
| `flowforge_messages_expired_total` | Counter | O | Plausible | TO FILL | NOT RUN |
| `flowforge_claims_total` | Counter | W | Plausible | TO FILL | NOT RUN |
| `flowforge_stream_messages` | Gauge | O | Plausible | TO FILL | NOT RUN |
| `flowforge_redis_command_seconds` | Histogram | O, W | Plausible | TO FILL | NOT RUN |
| `flowforge_reconciliations_total` | Counter | O | Plausible | TO FILL | NOT RUN |
| `flowforge_dependency_up` | Gauge | A, O, W | Plausible | TO FILL | NOT RUN |
| `flowforge_dependency_outage_seconds` | Histogram | A, O, W | Plausible | TO FILL | NOT RUN |

### Workers

| Metric | Type | From | Value proven by `test_every_number_is_right` | Tests of the developers | Status |
| --- | --- | --- | --- | --- | --- |
| `flowforge_workers` | Gauge | O | Plausible, and **equal to PostgreSQL** after the takeover | TO FILL | NOT RUN |
| `flowforge_worker_heartbeat_age_seconds` | Gauge | O | Plausible | TO FILL | NOT RUN |
| `flowforge_worker_places` | Gauge | W | Plausible | TO FILL | NOT RUN |
| `flowforge_worker_places_used` | Gauge | W | Plausible | TO FILL | NOT RUN |
| `flowforge_worker_messages_received` | Gauge | W | Plausible. Only its range | TO FILL | NOT RUN |
| `flowforge_handlers_abandoned_total` | Counter | W | Plausible | TO FILL | NOT RUN |
| `flowforge_worker_ends_total` | Counter | O, W | Plausible. `silent` only: `stopped` and `stuck` need a test of their own | TO FILL | NOT RUN |
| `flowforge_lease_renewals_total` | Counter | W | Plausible. `renewed` and `gone`: `failed` needs a test of its own | TO FILL | NOT RUN |
| `flowforge_leases` | Gauge | O | Plausible, and **equal to PostgreSQL** after the takeover. Only 0: open attempts need a test of their own | TO FILL | NOT RUN |
| `flowforge_attempts_lost_total` | Counter | O | **Equal to PostgreSQL**, each combination of labels | TO FILL | NOT RUN |
| `flowforge_loss_detection_seconds` | Histogram | O | **Equal to PostgreSQL**, each combination of labels, and the seconds | TO FILL | NOT RUN |

### PostgreSQL

| Metric | Type | From | Value proven by `test_every_number_is_right` | Tests of the developers | Status |
| --- | --- | --- | --- | --- | --- |
| `flowforge_db_pool_connections` | Gauge | A, O, W | Plausible | TO FILL | NOT RUN |
| `flowforge_db_checkout_seconds` | Histogram | A, O, W | Plausible | TO FILL | NOT RUN |
| `flowforge_db_transaction_seconds` | Histogram | A, O, W | Plausible | TO FILL | NOT RUN |
| `flowforge_db_statement_seconds` | Histogram | A, O, W | Plausible | TO FILL | NOT RUN |
| `flowforge_db_run_lock_wait_seconds` | Histogram | A, O, W | Plausible | TO FILL | NOT RUN |
| `flowforge_db_run_lock_held_seconds` | Histogram | A, O, W | Plausible | TO FILL | NOT RUN |
| `flowforge_state_loads_total` | Counter | O, W | Plausible | TO FILL | NOT RUN |
| `flowforge_db_server_connections` | Gauge | O | Plausible | TO FILL | NOT RUN |
| `flowforge_db_server_waiting` | Gauge | O | Plausible. Only its range: a waiting connection needs a test of its own | TO FILL | NOT RUN |
| `flowforge_db_oldest_transaction_seconds` | Gauge | O | Plausible. Only its range: an old transaction needs a test of its own | TO FILL | NOT RUN |
| `flowforge_db_deadlocks_total` | Counter | O | Plausible. Only 0: nothing here may cause a deadlock | TO FILL | NOT RUN |
| `flowforge_db_rollbacks_total` | Counter | O | Plausible | TO FILL | NOT RUN |
| `flowforge_db_size_bytes` | Gauge | O | Plausible | TO FILL | NOT RUN |

### Retries and recovery

| Metric | Type | From | Value proven by `test_every_number_is_right` | Tests of the developers | Status |
| --- | --- | --- | --- | --- | --- |
| `flowforge_step_retries_total` | Counter | W | **Equal to PostgreSQL**, each combination of labels | TO FILL | NOT RUN |
| `flowforge_step_retries_due_total` | Counter | O | **Equal to PostgreSQL**, each combination of labels | TO FILL | NOT RUN |
| `flowforge_retried_steps_total` | Counter | O, W | **Equal to PostgreSQL**, each combination of labels | TO FILL | NOT RUN |
| `flowforge_retry_lag_seconds` | Histogram | O | **Equal to PostgreSQL**, each combination of labels | TO FILL | NOT RUN |
| `flowforge_steps_overdue` | Gauge | O | Plausible, and **equal to PostgreSQL** after the takeover. Only 0: a number above 0 needs a test of its own | TO FILL | NOT RUN |
| `flowforge_oldest_overdue_step_seconds` | Gauge | O | Plausible. Only its range: a late step needs a test of its own | TO FILL | NOT RUN |
| `flowforge_recovery_runs_finished_total` | Counter | A, O, W | **Equal to PostgreSQL**, each combination of labels | TO FILL | NOT RUN |
| `flowforge_failures_open` | Gauge | O | Plausible, and **equal to PostgreSQL** after the takeover | TO FILL | NOT RUN |

### Process and system

| Metric | Type | From | Value proven by `test_every_number_is_right` | Tests of the developers | Status |
| --- | --- | --- | --- | --- | --- |
| `process_cpu_seconds_total` | Counter | A, O, W | Plausible | TO FILL | NOT RUN |
| `process_resident_memory_bytes` | Gauge | A, O, W | Plausible | TO FILL | NOT RUN |
| `process_open_fds` | Gauge | A, O, W | Plausible | TO FILL | NOT RUN |
| `process_start_time_seconds` | Gauge | A, O, W | Plausible | TO FILL | NOT RUN |
| `flowforge_process_threads` | Gauge | A, O, W | Plausible | TO FILL | NOT RUN |
| `flowforge_event_loop_delay_seconds` | Histogram | A, O, W | Plausible | TO FILL | NOT RUN |
| `flowforge_gc_pause_seconds` | Histogram | A, O, W | Plausible | TO FILL | NOT RUN |
| `flowforge_loop_pass_seconds` | Histogram | O, W | Plausible | TO FILL | NOT RUN |
| `flowforge_loop_last_success_seconds` | Gauge | O, W | Plausible | TO FILL | NOT RUN |
| `flowforge_snapshot_age_seconds` | Gauge | O | Plausible | TO FILL | NOT RUN |
| `flowforge_leader` | Gauge | O | Plausible | TO FILL | NOT RUN |
| `flowforge_build_info` | Gauge | A, O, W | Plausible | TO FILL | NOT RUN |

### API

| Metric | Type | From | Value proven by `test_every_number_is_right` | Tests of the developers | Status |
| --- | --- | --- | --- | --- | --- |
| `flowforge_http_request_seconds` | Histogram | A | Plausible | TO FILL | NOT RUN |
| `flowforge_http_requests_in_progress` | Gauge | A | Plausible. Only its range: a request that waits needs a test of its own | TO FILL | NOT RUN |
